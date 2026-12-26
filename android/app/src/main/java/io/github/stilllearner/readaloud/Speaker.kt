package io.github.stilllearner.readaloud

import android.content.Context
import android.media.AudioAttributes
import android.media.AudioFormat
import android.media.AudioTrack
import android.media.PlaybackParams
import android.os.Bundle
import android.speech.tts.TextToSpeech
import android.speech.tts.UtteranceProgressListener
import android.speech.tts.Voice
import java.io.File
import java.nio.ByteBuffer
import java.nio.ByteOrder
import java.util.Locale
import java.util.concurrent.ConcurrentHashMap
import java.util.concurrent.atomic.AtomicBoolean
import java.util.concurrent.atomic.AtomicInteger
import java.util.concurrent.atomic.AtomicLong
import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.CompletableDeferred
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.Job
import kotlinx.coroutines.channels.Channel
import kotlinx.coroutines.coroutineScope
import kotlinx.coroutines.delay
import kotlinx.coroutines.flow.Flow
import kotlinx.coroutines.launch
import kotlinx.coroutines.sync.Mutex
import kotlinx.coroutines.sync.withLock
import kotlinx.coroutines.withContext
import kotlinx.coroutines.withTimeoutOrNull
import kotlinx.coroutines.yield

const val MIN_SPEED = 1f
const val MAX_SPEED = 4f

/** Audio of one sentence at normal speed, and the frame at which each word starts. */
class Clip(val audio: ShortArray, val rate: Int, val starts: IntArray)

/** Makes speech with the phone's own voices. */
class Voices(private val context: Context) {
    private val folder = File(context.cacheDir, "speech").apply {
        deleteRecursively()
        mkdirs()
    }
    private var ready = CompletableDeferred<Boolean>()
    private var chosen: Voice? = null
    private val sample = AtomicInteger()
    private val jobs = ConcurrentHashMap<String, Recording>()
    private val lock = Mutex()
    private val cache = object : LinkedHashMap<String, Clip>(32, 0.75f, true) {
        override fun removeEldestEntry(eldest: Map.Entry<String, Clip>) = size > 24
    }

    private class Recording {
        val done = CompletableDeferred<Boolean>()
        val marks = ArrayList<IntArray>()
    }

    private val listener = object : UtteranceProgressListener() {
            override fun onStart(id: String) = Unit

            override fun onDone(id: String) {
                jobs[id]?.done?.complete(true)
            }

            @Deprecated("Deprecated in Java")
            override fun onError(id: String) {
                jobs[id]?.done?.complete(false)
            }

            override fun onError(id: String, code: Int) {
                jobs[id]?.done?.complete(false)
            }

            override fun onStop(id: String, interrupted: Boolean) {
                jobs[id]?.done?.complete(false)
            }

            override fun onRangeStart(id: String, start: Int, end: Int, frame: Int) {
                jobs[id]?.let { synchronized(it.marks) { it.marks.add(intArrayOf(start, end, frame)) } }
            }
        }

    private var tts = connect()

    private fun connect(): TextToSpeech {
        val answer = CompletableDeferred<Boolean>()
        ready = answer
        return TextToSpeech(context) { answer.complete(it == TextToSpeech.SUCCESS) }
            .apply { setOnUtteranceProgressListener(listener) }
    }

    /** Android may stop the voice service at any time, to update it or to free memory. */
    private suspend fun reconnect(): Boolean {
        runCatching { tts.shutdown() }
        tts = connect()
        return isAvailable().also { if (it) chosen?.let { voice -> tts.voice = voice } }
    }

    suspend fun isAvailable() = withTimeoutOrNull(10_000) { ready.await() } ?: false

    /** Voices that work without a connection, or can be made to by downloading them once. */
    suspend fun list(): List<Voice> {
        if (!isAvailable()) return emptyList()
        suspend fun ask() = withContext(Dispatchers.IO) { runCatching { tts.voices }.getOrNull() }
        val found = ask()?.takeIf { it.isNotEmpty() }
            ?: lock.withLock { if (reconnect()) ask() else null }
        return found.orEmpty()
            .filter { !it.isNetworkConnectionRequired }
            .sortedWith(compareBy({ it.locale.displayName }, { -it.quality }, { it.name }))
    }

    suspend fun choose(name: String?): Voice? {
        val voices = list()
        val own = Locale.getDefault()
        val ready = voices.filter(::isInstalled)
        val voice = voices.find { it.name == name }
            ?: ready.find { it.name == runCatching { tts.defaultVoice }.getOrNull()?.name }
            ?: ready.find { it.locale == own }
            ?: ready.find { it.locale.language == own.language }
            ?: ready.firstOrNull()
        lock.withLock {
            voice?.let { tts.voice = it }
            chosen = voice
            synchronized(cache) { cache.clear() }
        }
        return voice
    }

    /** Say something out loud at once, to try a voice. */
    suspend fun trySaying(text: String, voice: Voice, then: Voice?) = lock.withLock {
        tts.voice = voice
        if (tts.speak(text, TextToSpeech.QUEUE_FLUSH, null, "try") != TextToSpeech.SUCCESS && reconnect()) {
            tts.voice = voice
            tts.speak(text, TextToSpeech.QUEUE_FLUSH, null, "try")
        }
        then?.let { tts.voice = it }
    }

    suspend fun make(sentence: Sentence): Clip {
        synchronized(cache) { cache[sentence.text] }?.let { return it }
        return lock.withLock {
            record(sentence)
                ?: (if (reconnect()) record(sentence) else null)
                ?: throw ReaderException("This voice could not speak. Try another one.")
        }
    }

    private suspend fun record(sentence: Sentence): Clip? {
        val id = "s${sample.incrementAndGet()}"
        val file = File(folder, "$id.wav")
        val job = Recording()
        jobs[id] = job
        try {
            if (tts.synthesizeToFile(sentence.text, Bundle(), file, id) != TextToSpeech.SUCCESS) return null
            if (withTimeoutOrNull(30_000) { job.done.await() } != true) return null
            val clip = withContext(Dispatchers.IO) {
                val (audio, rate) = readWave(file)
                val marks = synchronized(job.marks) { job.marks.toList() }
                Clip(audio, rate, wordStarts(sentence, marks, audio, rate))
            }
            synchronized(cache) { cache[sentence.text] = clip }
            return clip
        } finally {
            jobs.remove(id)
            file.delete()
        }
    }

    val serviceName: String? get() = tts.defaultEngine

    companion object {
        fun isInstalled(voice: Voice) =
            TextToSpeech.Engine.KEY_FEATURE_NOT_INSTALLED !in voice.features.orEmpty()
    }
}

/** The frame at which each word starts: as reported by the voice, or else estimated. */
internal fun wordStarts(
    sentence: Sentence, marks: List<IntArray>, audio: ShortArray, rate: Int,
): IntArray {
    val timed = readMarks(marks, sentence.text.length, audio.size)
        ?: return estimateStarts(sentence, audio, rate)
    val starts = sentence.starts
    val out = IntArray(starts.size)
    var last = 0
    for (n in starts.indices) {
        val from = starts[n]
        if (from >= 0) {
            val to = (n + 1 until starts.size).firstOrNull { starts[it] > from }
                ?.let { starts[it] } ?: sentence.text.length
            val mark = timed.firstOrNull { it.first in from until to }
                ?: timed.lastOrNull { it.first < from }
            last = maxOf(last, mark?.second ?: 0)
        }
        out[n] = last
    }
    return out
}

/**
 * Turn range reports into (character, frame) pairs, or null if they are of no use.
 *
 * Reports should hold start, end and frame. When speech goes to a file, Android passes
 * them on as frame, start and end instead, so the order has to be worked out.
 */
internal fun readMarks(marks: List<IntArray>, length: Int, frames: Int): List<Pair<Int, Int>>? {
    if (marks.isEmpty()) return null
    val regular = marks.all { (start, end, _) -> start in 0 until end && end <= length }
    val shifted = marks.all { (_, start, end) -> start in 0 until end && end <= length }
    val pairs = when {
        regular -> marks.map { (start, _, frame) -> start to frame }
        shifted -> marks.map { (frame, start, _) -> start to frame }
        else -> return null
    }.sortedBy { it.first }
    val times = pairs.map { it.second }
    val sound = times.all { it in 0..frames } && times == times.sorted() &&
        times.distinct().size > times.size / 2
    return pairs.takeIf { sound && (pairs.size > 1 || length < 12) }
}

/**
 * Approximate word starts for voices that report nothing useful. Speech time is shared
 * out by the length of the words, and pauses in the sound are pinned to punctuation.
 */
internal fun estimateStarts(sentence: Sentence, audio: ShortArray, rate: Int): IntArray {
    val text = sentence.text
    val starts = sentence.starts
    val step = maxOf(1, rate / 100)
    val level = FloatArray(audio.size / step) { n ->
        var sum = 0.0
        for (k in n * step until (n + 1) * step) sum += audio[k] * audio[k].toDouble()
        kotlin.math.sqrt(sum / step).toFloat()
    }
    if (level.isEmpty()) return IntArray(starts.size)
    val limit = maxOf(130f, 0.04f * level.sorted()[level.size * 95 / 100])
    val loud = level.indices.filter { level[it] > limit }
    if (loud.isEmpty()) return IntArray(starts.size)
    val first = loud.first() * step
    val pauses = loud.zipWithNext().filter { (a, b) -> b - a > 12 }
        .map { (a, b) -> (a + 1) * step to b * step }

    // "before[k]" is how much there is to say before character k of the text.
    val before = FloatArray(text.length + 1)
    for (k in text.indices) {
        before[k + 1] = before[k] + if (text[k].isLetter()) 1f else if (text[k].isDigit()) 3f else 0.4f
    }
    val total = before.last()
    val voiced = ((loud.last() + 1) * step - first - pauses.sumOf { (a, b) -> b - a }).toFloat()
    val anchors = arrayListOf(0f to 0f)
    var used = 0
    val stops = text.indices.filter { it + 1 < text.length && text[it] in ",;:.!?—–" && text[it + 1] == ' ' }
    for ((start, stop) in pauses) {
        val at = (start - first - used).toFloat()
        used += stop - start
        val (said, time) = anchors.last()
        val best = stops.map { before[it + 1] }.filter { it > said }
            .minByOrNull { kotlin.math.abs(time + (it - said) / (total - said) * (voiced - time) - at) }
            ?: continue
        val guess = time + (best - said) / (total - said) * (voiced - time)
        if (kotlin.math.abs(guess - at) < 0.6f * rate) anchors.add(best to at)
    }
    anchors.add(total to voiced)

    var last = 0
    return IntArray(starts.size) { n ->
        val from = starts[n]
        if (from > 0) {
            val say = before[from]
            val k = anchors.indexOfFirst { it.first >= say }.coerceAtLeast(1)
            val (x0, y0) = anchors[k - 1]
            val (x1, y1) = anchors[k]
            var frame = first + 1 + if (x1 > x0) y0 + (say - x0) / (x1 - x0) * (y1 - y0) else y0
            for ((start, stop) in pauses) {
                if (frame <= start) break
                frame += stop - start
            }
            last = maxOf(last, frame.toInt().coerceAtMost(audio.size))
        }
        last
    }
}

internal fun readWave(file: File): Pair<ShortArray, Int> {
    val data = ByteBuffer.wrap(file.readBytes()).order(ByteOrder.LITTLE_ENDIAN)
    var rate = 0
    var channels = 1
    var position = 12
    while (position + 8 <= data.limit()) {
        val name = String(data.array(), position, 4, Charsets.US_ASCII)
        val size = data.getInt(position + 4)
        val body = position + 8
        if (name == "fmt ") {
            channels = data.getShort(body + 2).toInt()
            rate = data.getInt(body + 4)
            if (data.getShort(body + 14).toInt() != 16) break
        } else if (name == "data" && rate > 0) {
            val room = data.limit() - body
            val bytes = if (size in 1..room) size else room
            val samples = ShortArray(bytes / 2)
            data.position(body)
            data.asShortBuffer().get(samples)
            if (channels == 1) return samples to rate
            return ShortArray(samples.size / channels) { samples[it * channels] } to rate
        }
        position = body + maxOf(0, size) + (size and 1)
    }
    throw ReaderException("This voice returned sound in an unknown format.")
}

/** Plays sentences in a row and tells which word is being heard. */
class Speaker(private val scope: CoroutineScope, private val voices: Voices) {
    private var session: Session? = null

    var speed = 1f
        set(value) {
            field = value.coerceIn(MIN_SPEED, MAX_SPEED)
            session?.applySpeed()
        }

    /** [sentences] gives each sentence with the word to start it from. */
    fun play(
        sentences: Flow<Pair<Sentence, Int>>,
        onStart: () -> Unit,
        onWord: (WordRef, Sentence) -> Unit,
        onEnd: (ReaderException?) -> Unit,
    ) {
        stop()
        val mine = Session(onStart, onWord)
        session = mine
        mine.job = scope.launch {
            val problem = try {
                mine.perform(sentences)
                null
            } catch (problem: ReaderException) {
                problem
            } finally {
                mine.release()
            }
            if (session === mine) {
                session = null
                onEnd(problem)
            }
        }
    }

    fun pause() = session?.pause()

    fun resume() = session?.resume()

    fun stop() {
        session?.let {
            session = null
            it.job?.cancel()
            it.release()
        }
    }

    private class Entry(val from: Long, val sentence: Sentence, val clip: Clip, val first: Int) {
        val skipped = if (first > 0) clip.starts[first] else 0
    }

    private inner class Session(
        private val onStart: () -> Unit,
        private val onWord: (WordRef, Sentence) -> Unit,
    ) {
        var job: Job? = null
        private val lock = Any()
        private var track: AudioTrack? = null
        private var released = false
        private var paused = false
        private val timeline = ArrayDeque<Entry>()

        fun applySpeed() = synchronized(lock) {
            track?.runCatching { playbackParams = PlaybackParams().setSpeed(speed).setPitch(1f) }
        }

        fun pause() = synchronized(lock) {
            paused = true
            track?.pause()
        }

        fun resume() = synchronized(lock) {
            paused = false
            track?.play()
            applySpeed()
        }

        fun release() = synchronized(lock) {
            released = true
            track?.runCatching {
                pause()
                flush()
                release()
            }
            track = null
        }

        private fun open(rate: Int) = synchronized(lock) {
            if (released) throw CancellationException()
            track ?: newTrack(rate).also {
                track = it
                applySpeed()
                if (!paused) it.play()
            }
        }

        suspend fun perform(sentences: Flow<Pair<Sentence, Int>>) = coroutineScope {
            val clips = Channel<Entry>(4)
            launch {
                sentences.collect { (sentence, first) ->
                    clips.send(Entry(0, sentence, voices.make(sentence), first))
                }
                clips.close()
            }
            val written = AtomicLong()
            val finished = AtomicBoolean()
            launch(Dispatchers.IO) {
                var rate = 0
                for (next in clips) {
                    rate = next.clip.rate
                    val player = open(rate)
                    val entry = Entry(written.get(), next.sentence, next.clip, next.first)
                    synchronized(timeline) { timeline.add(entry) }
                    written.addAndGet(write(player, entry.clip.audio, entry.skipped))
                    val gap = if (entry.sentence.endsParagraph) 0.38f else 0.12f
                    written.addAndGet(write(player, ShortArray((gap * rate).toInt()), 0))
                }
                // Push the last words out of the time-stretcher.
                if (rate > 0) write(open(rate), ShortArray(rate), 0)
                finished.set(true)
            }
            follow(written, finished)
        }

        /** Follow the sound card and report words as they are heard. */
        private suspend fun follow(written: AtomicLong, finished: AtomicBoolean) {
            var shown = -1
            var current: Entry? = null
            var started = false
            while (true) {
                val head = synchronized(lock) {
                    track?.runCatching { playbackHeadPosition.toLong() and 0xffffffffL }?.getOrNull()
                } ?: 0L
                if (head > 0 && !started) {
                    started = true
                    onStart()
                }
                while (started) {
                    val next = synchronized(timeline) {
                        timeline.firstOrNull()?.takeIf { it.from <= head }?.also { timeline.removeFirst() }
                    } ?: break
                    current?.let { report(it, Long.MAX_VALUE, shown) }
                    current = next
                    shown = next.first - 1
                }
                current?.let { shown = report(it, head, shown) }
                if (finished.get() && head >= written.get()) return
                delay(15)
            }
        }

        private fun report(entry: Entry, head: Long, before: Int): Int {
            val place = if (head == Long.MAX_VALUE) head else head - entry.from + entry.skipped
            var shown = before
            while (shown + 1 < entry.clip.starts.size && entry.clip.starts[shown + 1] <= place) {
                shown++
                if (entry.sentence.starts[shown] >= 0) onWord(entry.sentence.words[shown], entry.sentence)
            }
            return shown
        }

        private suspend fun write(player: AudioTrack, audio: ShortArray, from: Int): Long {
            var at = from
            while (at < audio.size) {
                yield()
                val count = synchronized(lock) {
                    if (released) throw CancellationException()
                    player.write(audio, at, minOf(2048, audio.size - at), AudioTrack.WRITE_NON_BLOCKING)
                }
                if (count < 0) throw ReaderException("The sound output stopped working.")
                if (count == 0) delay(10) // the buffer is full, or playback is paused
                at += count
            }
            return (audio.size - from).toLong()
        }
    }

    private fun newTrack(rate: Int): AudioTrack {
        val least = AudioTrack.getMinBufferSize(
            rate, AudioFormat.CHANNEL_OUT_MONO, AudioFormat.ENCODING_PCM_16BIT,
        )
        return AudioTrack.Builder()
            .setAudioAttributes(ATTRIBUTES)
            .setAudioFormat(
                AudioFormat.Builder()
                    .setEncoding(AudioFormat.ENCODING_PCM_16BIT)
                    .setSampleRate(rate)
                    .setChannelMask(AudioFormat.CHANNEL_OUT_MONO)
                    .build(),
            )
            // Enough for a fifth of a second at the highest speed.
            .setBufferSizeInBytes(maxOf(least * 5, (rate * 2 * 0.2f * MAX_SPEED).toInt()))
            .setTransferMode(AudioTrack.MODE_STREAM)
            .build()
    }

    companion object {
        val ATTRIBUTES: AudioAttributes = AudioAttributes.Builder()
            .setUsage(AudioAttributes.USAGE_MEDIA)
            .setContentType(AudioAttributes.CONTENT_TYPE_SPEECH)
            .build()
    }
}
