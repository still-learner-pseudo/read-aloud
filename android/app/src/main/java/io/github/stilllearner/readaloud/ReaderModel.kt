package io.github.stilllearner.readaloud

import android.app.Application
import android.content.Context
import android.content.Intent
import android.graphics.Bitmap
import android.net.Uri
import android.provider.OpenableColumns
import android.speech.tts.Voice
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.setValue
import java.io.File
import java.util.UUID
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.Job
import kotlinx.coroutines.MainScope
import kotlinx.coroutines.delay
import kotlinx.coroutines.flow.Flow
import kotlinx.coroutines.flow.flow
import kotlinx.coroutines.launch
import kotlinx.coroutines.withContext

class ReadAloudApp : Application() {
    /** Shared by the screen and the playback service, so reading outlives the screen. */
    val model by lazy { ReaderModel(this) }
}

enum class Playback { STOPPED, LOADING, PLAYING, PAUSED }

class ReaderModel(private val app: Application) {
    private val scope: CoroutineScope = MainScope()
    private val engine = Engine(app)
    private val settings = app.getSharedPreferences("settings", Context.MODE_PRIVATE)
    val voices = Voices(app)
    private val speaker = Speaker(scope, voices)

    var recent by mutableStateOf<List<RecentDocument>>(emptyList())
        private set
    var busy by mutableStateOf(true)
        private set
    var message by mutableStateOf<String?>(null)
    var passwordFor by mutableStateOf<String?>(null)
        private set

    var document by mutableStateOf<OpenDocument?>(null)
        private set
    var page by mutableStateOf(0)
        private set
    var text by mutableStateOf(PageText(emptyList(), emptyList()))
        private set
    var word by mutableStateOf<WordRef?>(null)
        private set
    var sentence by mutableStateOf<Sentence?>(null)
        private set
    var playback by mutableStateOf(Playback.STOPPED)
        private set
    var speed by mutableStateOf(settings.getFloat("speed", 1f))
        private set
    var first by mutableStateOf(1)
        private set
    var last by mutableStateOf(1)
        private set
    var options by mutableStateOf(Options())
        private set
    var bookmarks by mutableStateOf<List<Bookmark>>(emptyList())
        private set
    var voice by mutableStateOf<Voice?>(null)
        private set

    val isReading get() = playback == Playback.PLAYING || playback == Playback.LOADING

    private var saver: Job? = null
    private var turning: Job? = null

    init {
        speaker.speed = speed
        scope.launch {
            recent = engine.recent()
            busy = false
        }
        scope.launch {
            voice = voices.choose(settings.getString("voice", null))
            if (voice == null) message = "No voice was found on this device. See Voice in the options."
        }
    }

    // --- documents ---

    fun openUri(uri: Uri) = working {
        val name = withContext(Dispatchers.IO) { nameOf(uri) }
        val incoming = File(app.cacheDir, "incoming-${UUID.randomUUID()}")
        try {
            withContext(Dispatchers.IO) {
                app.contentResolver.openInputStream(uri)?.use { source ->
                    incoming.outputStream().use(source::copyTo)
                } ?: throw ReaderException("This file could not be opened.")
            }
            load(engine.add(incoming.path, name), null)
        } finally {
            incoming.delete()
        }
    }

    fun openRecent(key: String, password: String? = null) = working { load(key, password) }

    fun forget(key: String) = working {
        engine.forget(key)
        recent = engine.recent()
    }

    fun cancelPassword() {
        passwordFor = null
    }

    private fun working(work: suspend () -> Unit) {
        scope.launch {
            busy = true
            try {
                work()
            } catch (problem: ReaderException) {
                message = problem.message
            } catch (_: java.io.IOException) {
                message = "This file could not be opened."
            } catch (_: SecurityException) {
                message = "This file could not be opened."
            } finally {
                busy = false
            }
        }
    }

    private fun nameOf(uri: Uri): String {
        val columns = arrayOf(OpenableColumns.DISPLAY_NAME)
        val name = runCatching {
            app.contentResolver.query(uri, columns, null, null, null)?.use {
                if (it.moveToFirst()) it.getString(0) else null
            }
        }.getOrNull() ?: uri.lastPathSegment ?: "Document"
        if ('.' in name) return name
        val type = app.contentResolver.getType(uri)
        val suffix = android.webkit.MimeTypeMap.getSingleton().getExtensionFromMimeType(type)
        return if (suffix != null) "$name.$suffix" else name
    }

    private suspend fun load(key: String, password: String?) {
        halt()
        savePosition()
        engine.prepare(key)
        val opened = try {
            engine.open(key, password)
        } catch (problem: ReaderException) {
            if (!problem.passwordNeeded) throw problem
            if (password != null) message = "That password did not work."
            passwordFor = key
            return
        }
        passwordFor = null
        word = null
        sentence = null
        first = opened.first
        last = opened.last
        options = opened.options
        bookmarks = opened.bookmarks
        val place = opened.position
        page = place?.page ?: 0
        text = engine.pageText(page)
        word = place?.let { engine.nearestWord(it) }
        document = opened
        message = when {
            place != null -> "Back on page ${page + 1}, where you stopped."
            !opened.hasText -> "These pages are pictures without text, so they cannot be read aloud."
            opened.foundMargins -> "Repeated headers or footers were found and will be skipped."
            else -> null
        }
    }

    fun close() {
        halt()
        scope.launch {
            savePosition()
            document = null
            recent = engine.recent()
        }
    }

    suspend fun render(page: Int, scale: Float): Bitmap = engine.render(page, scale)

    // --- pages ---

    /** Turn to a page. Reading goes on there if it was going on. */
    fun turnTo(index: Int) {
        val pages = document?.sizes?.size ?: return
        if (index !in 0 until pages || index == page) return
        val wasReading = isReading
        halt()
        word = null
        sentence = null
        scope.launch {
            show(index)
            if (wasReading) readFrom(index, null) else savePosition()
        }
    }

    private suspend fun show(index: Int) {
        val next = engine.pageText(index)
        page = index
        text = next
    }

    // --- reading ---

    fun toggle() {
        when (playback) {
            Playback.PLAYING, Playback.LOADING -> pause()
            Playback.PAUSED -> resume()
            Playback.STOPPED -> readFrom(word?.page ?: page, word)
        }
    }

    fun pause() {
        if (!isReading) return
        speaker.pause()
        playback = Playback.PAUSED
        saver?.cancel()
        scope.launch { savePosition() }
    }

    fun resume() {
        if (playback != Playback.PAUSED) return
        speaker.resume()
        playback = Playback.PLAYING
        startService()
    }

    private fun halt() {
        speaker.stop()
        saver?.cancel()
        playback = Playback.STOPPED
    }

    fun stop() {
        halt()
        scope.launch { savePosition() }
    }

    fun readFrom(start: Int, from: WordRef?) {
        if (document == null) return
        if (voice == null) {
            message = "Choose a voice in the options first."
            return
        }
        if (start + 1 !in first..last) {
            first = minOf(first, start + 1)
            last = maxOf(last, start + 1)
            scope.launch { engine.setRange(first, last) }
            message = "Now reading pages $first to $last."
        }
        halt()
        word = from
        playback = Playback.LOADING
        startService()
        speaker.play(
            sentences(start, from, last - 1),
            onStart = { if (playback == Playback.LOADING) playback = Playback.PLAYING },
            onWord = ::heard,
            onEnd = { problem ->
                saver?.cancel()
                playback = Playback.STOPPED
                message = problem?.message
                    ?: if (last == document?.sizes?.size) "The end." else "Finished page $last."
                scope.launch { savePosition() }
            },
        )
        saver = scope.launch {
            while (true) {
                delay(4000)
                savePosition()
            }
        }
    }

    fun readRange() {
        val start = first - 1
        halt()
        word = null
        sentence = null
        scope.launch {
            show(start)
            readFrom(start, null)
        }
    }

    private fun heard(at: WordRef, spoken: Sentence) {
        word = at
        sentence = spoken
        if (at.page != page && turning?.isActive != true) turning = scope.launch { show(at.page) }
    }

    /** Every sentence from a page, or from a word on it, to the end of page [end]. */
    private fun sentences(start: Int, from: WordRef?, end: Int): Flow<Pair<Sentence, Int>> = flow {
        var target = from
        for (index in start..end) {
            val all = engine.sentences(index, end, resumed = index > start)
            var skip = 0
            var at = 0
            target?.let { wanted ->
                val n = all.indexOfFirst { wanted in it.words }
                if (n >= 0) {
                    skip = n
                    at = all[n].words.indexOf(wanted)
                }
            }
            target = null
            all.drop(skip).forEachIndexed { n, sentence -> emit(sentence to if (n == 0) at else 0) }
        }
    }

    /** Move to the sentence before or after. */
    fun step(by: Int) {
        val here = word ?: return toggle()
        scope.launch {
            var index = here.page
            var all = engine.sentences(index, last - 1, false)
            var target = maxOf(0, all.indexOfFirst { here in it.words }) + by
            while (target !in all.indices) {
                index += by
                if (index + 1 !in first..last) return@launch
                all = engine.sentences(index, last - 1, by > 0)
                target = if (by > 0) 0 else all.size - 1
                if (all.isEmpty()) target = -1
            }
            val start = all[target].words.first()
            val wasReading = isReading
            if (start.page != page) show(start.page)
            if (wasReading) {
                readFrom(start.page, start)
            } else {
                halt()
                word = start
                sentence = all[target]
                savePosition()
            }
        }
    }

    fun changeSpeed(value: Float) {
        speed = (Math.round(value * 20) / 20f).coerceIn(MIN_SPEED, MAX_SPEED)
        speaker.speed = speed
        settings.edit().putFloat("speed", speed).apply()
    }

    fun changeVoice(chosen: Voice) {
        val wasReading = isReading
        val from = word
        halt()
        scope.launch {
            voice = voices.choose(chosen.name)
            settings.edit().putString("voice", chosen.name).apply()
            if (wasReading) readFrom(from?.page ?: page, from)
        }
    }

    fun tryVoice(candidate: Voice) {
        if (isReading) pause()
        scope.launch {
            voices.trySaying("This is how I sound when I read to you.", candidate, voice)
        }
    }

    // --- options ---

    fun changeRange(from: Int, to: Int) {
        val pages = document?.sizes?.size ?: return
        first = from.coerceIn(1, pages)
        last = to.coerceIn(first, pages)
        scope.launch { engine.setRange(first, last) }
        if (isReading) {
            val here = word
            if (here != null && here.page + 1 in first..last) readFrom(here.page, here) else stop()
        }
    }

    fun changeMargins(top: Float, bottom: Float) = change { engine.setMargins(top, bottom) }

    fun findMargins() = change {
        engine.findMargins().also {
            message = if (it.top > 0 || it.bottom > 0) {
                "Headers or footers were found and marked."
            } else {
                "No repeated headers or footers were found."
            }
        }
    }

    fun changeSkip(kinds: Set<String>, citations: Boolean) =
        change { engine.setSkip(kinds, citations) }

    /** Change what is read without losing the place. */
    private fun change(work: suspend () -> Options) {
        if (document == null) return
        val wasReading = isReading
        val place = word?.takeIf { it.page == page }?.let { text.words.getOrNull(it.index) }
            ?.rects?.first()?.let { Bookmark(page, it.centerX(), it.centerY(), "") }
        halt()
        scope.launch {
            options = work()
            text = engine.pageText(page)
            sentence = null
            word = place?.let { engine.nearestWord(it) }
            if (wasReading) readFrom(page, word)
        }
    }

    // --- bookmarks and position ---

    fun addBookmark() {
        if (document == null) return
        scope.launch {
            val (added, all) = engine.addBookmark(page, word?.takeIf { it.page == page }?.index ?: -1)
            bookmarks = all
            message = if (added) "Bookmark added on page ${page + 1}." else "This spot already has a bookmark."
        }
    }

    fun openBookmark(mark: Bookmark) {
        val wasReading = isReading
        halt()
        sentence = null
        word = null
        scope.launch {
            show(mark.page)
            word = engine.nearestWord(mark)
            if (wasReading) readFrom(mark.page, word) else savePosition()
        }
    }

    fun removeBookmark(index: Int) {
        scope.launch { bookmarks = engine.removeBookmark(index) }
    }

    private suspend fun savePosition() {
        if (document == null) return
        val at = word
        engine.savePosition(at?.page ?: page, at?.index ?: -1)
    }

    fun saveSoon() {
        scope.launch { savePosition() }
    }

    private fun startService() {
        app.startForegroundService(Intent(app, PlaybackService::class.java))
    }
}
