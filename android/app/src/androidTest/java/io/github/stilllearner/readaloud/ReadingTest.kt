package io.github.stilllearner.readaloud

import android.content.Intent
import android.net.Uri
import android.os.SystemClock
import android.util.Log
import android.view.InputDevice
import android.view.MotionEvent
import androidx.test.ext.junit.runners.AndroidJUnit4
import androidx.test.platform.app.InstrumentationRegistry
import java.io.File
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.delay
import kotlinx.coroutines.runBlocking
import kotlinx.coroutines.withContext
import org.junit.Assert.assertEquals
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Assume.assumeTrue
import org.junit.Before
import org.junit.Test
import org.junit.runner.RunWith

/** Drives the whole app, apart from its screens, with the real engine and the real voice. */
@RunWith(AndroidJUnit4::class)
class ReadingTest {
    private val app =
        InstrumentationRegistry.getInstrumentation().targetContext.applicationContext as ReadAloudApp
    private val model get() = app.model

    private val paragraphs = (1..24).map {
        "Paragraph $it says that the river slows and begins to wander from side to side [$it]. " +
            "It then reaches the sea."
    }

    private fun <T> ui(block: suspend () -> T): T =
        runBlocking { withContext(Dispatchers.Main) { block() } }

    private fun waitFor(what: String, seconds: Int = 40, condition: () -> Boolean) = runBlocking {
        repeat(seconds * 50) {
            if (withContext(Dispatchers.Main) { condition() }) return@runBlocking
            delay(20)
        }
        throw AssertionError("Timed out waiting for $what; message: ${model.message}")
    }

    private fun wordText() = model.word?.let { model.text.words.getOrNull(it.index)?.text }

    @Before
    fun openDocument() {
        ui { model.close() }
        waitFor("the engine") { !model.busy && model.document == null }
        ui { model.recent.forEach { model.forget(it.key) } }
        waitFor("an empty list") { !model.busy && model.recent.isEmpty() }
        val file = File(app.cacheDir, "river story.txt").apply { writeText(paragraphs.joinToString("\n\n")) }
        ui { model.openUri(Uri.fromFile(file)) }
        waitFor("the document") { model.document != null && !model.busy }
    }

    @Test
    fun textFileBecomesPagesWithEveryWordOnce() {
        assertEquals("river story.txt", model.document!!.name)
        val pages = model.document!!.sizes.size
        assertTrue("only $pages page", pages > 1)
        val engine = Engine(app)
        val spoken = runBlocking {
            engine.recent()
            engine.open(model.document!!.key, null)
            (0 until pages).flatMap { engine.sentences(it, pages - 1, it > 0) }.joinToString(" ") { it.text }
        }
        assertEquals(paragraphs.joinToString(" ") { it.replace(Regex(" \\[\\d+]"), "") }, spoken)
        val picture = runBlocking { engine.render(0, 1f) }
        assertEquals(482, picture.width)
    }

    private fun sentence(text: String): Sentence {
        val words = text.split(" ")
        var at = 0
        val starts = IntArray(words.size) { n -> text.indexOf(words[n], at).also { at = it + 1 } }
        return Sentence(text, words.indices.map { WordRef(0, it) }, starts, true)
    }

    @Test
    fun voiceReportsWhenWordsAreSpoken() {
        waitFor("a voice") { model.voice != null }
        val errors = ArrayList<Float>()
        for (text in listOf(
            "The river slows, and then it begins to wander.",
            "Fast water carries stones and gravel along its bed, and the stones grind the valley deeper every year.",
        )) {
            val sentence = sentence(text)
            val clip = runBlocking { model.voices.make(sentence) }
            val seconds = clip.starts.map { it.toFloat() / clip.rate }
            Log.i("ReadingTest", "voice ${model.voice?.name} length ${clip.audio.size.toFloat() / clip.rate} starts $seconds")
            assertTrue(clip.audio.maxOf { it.toInt() } > 1000)
            assertEquals(seconds.sorted(), seconds)
            assertEquals("words share a time", seconds.size, seconds.distinct().size)
            assertTrue(seconds.last() > 0.6f * clip.audio.size / clip.rate)
            assertTrue(seconds.last() < clip.audio.size.toFloat() / clip.rate)
            estimateStarts(sentence, clip.audio, clip.rate)
                .forEachIndexed { n, frame -> errors.add(kotlin.math.abs(frame.toFloat() / clip.rate - seconds[n])) }
        }
        errors.sort()
        Log.i("ReadingTest", "estimate is off by ${errors[errors.size / 2]} s (median), ${errors.last()} s (worst)")
        assertTrue("estimate too far off: $errors", errors[errors.size / 2] < 0.2f)
    }

    @Test
    fun timingReportsAreReadInEitherOrder() {
        val wanted = listOf(0 to 360, 4 to 2639, 10 to 10079)
        val shifted = listOf(intArrayOf(360, 0, 3), intArrayOf(2639, 4, 9), intArrayOf(10079, 10, 15))
        val regular = listOf(intArrayOf(0, 3, 360), intArrayOf(4, 9, 2639), intArrayOf(10, 15, 10079))
        assertEquals(wanted, readMarks(shifted, 46, 67388))
        assertEquals(wanted, readMarks(regular, 46, 67388))
        assertNull(readMarks(emptyList(), 46, 67388))
        assertNull(readMarks(regular.map { (a, b, _) -> intArrayOf(a, b, 0) }, 46, 67388))
    }

    @Test
    fun readsPausesChangesSpeedAndTurnsThePage() {
        waitFor("a voice") { model.voice != null }
        val heard = ArrayList<WordRef>()
        ui {
            model.changeSpeed(4f)
            model.toggle()
        }
        waitFor("the first word") { model.playback == Playback.PLAYING && model.word != null }
        val began = System.nanoTime()
        waitFor("page two", 90) {
            model.word?.let { if (heard.lastOrNull() != it) heard.add(it) }
            model.page == 1 && model.word?.page == 1
        }
        val minutes = (System.nanoTime() - began) / 6e10
        Log.i("ReadingTest", "words a minute at 4x: ${heard.size / minutes}")
        assertEquals("words went backwards", heard.sortedWith(compareBy({ it.page }, { it.index })), heard)

        ui { model.pause() }
        val place = model.word
        runBlocking { delay(700) }
        assertEquals(place, model.word)
        ui {
            model.changeSpeed(1f)
            model.toggle()
        }
        waitFor("reading to go on") { model.word != place }
        assertTrue(model.word!!.index > place!!.index)
        ui { model.stop() }
        assertEquals(Playback.STOPPED, model.playback)
    }

    @Test
    fun startsFromAChosenWordAndComesBackToIt() {
        waitFor("a voice") { model.voice != null }
        val index = model.text.words.indexOfFirst { it.text == "wander" }
        ui { model.readFrom(0, WordRef(0, index)) }
        waitFor("the word") { model.word == WordRef(0, index) && model.playback == Playback.PLAYING }
        waitFor("a later word") { model.word!!.index > index + 3 }
        ui {
            model.pause()
            model.addBookmark()
        }
        waitFor("the bookmark") { model.bookmarks.size == 1 }
        val stopped = wordText()
        val key = model.document!!.key
        ui { model.close() }
        waitFor("the list") { model.document == null && model.recent.isNotEmpty() }
        ui { model.openRecent(key) }
        waitFor("the document again") { model.document != null && !model.busy }
        assertEquals(stopped, wordText())
        assertEquals(1, model.bookmarks.size)
    }

    @Test
    fun readingSurvivesTheVoiceServiceBeingStopped() {
        waitFor("a voice") { model.voice != null }
        val shell = InstrumentationRegistry.getInstrumentation().uiAutomation
        val service = model.voices.serviceName!!
        shell.executeShellCommand("am force-stop $service").close()
        runBlocking { delay(1500) }
        ui { model.toggle() }
        waitFor("reading after a stop") { model.playback == Playback.PLAYING && (model.word?.index ?: 0) > 3 }
        ui { model.pause() }
        assertTrue(runBlocking { model.voices.list() }.isNotEmpty())
    }

    @Test
    fun rangeEndsTheReading() {
        waitFor("a voice") { model.voice != null }
        val pages = model.document!!.sizes.size
        ui {
            model.changeSpeed(4f)
            model.changeRange(pages, pages)
            model.readRange()
        }
        waitFor("the last page") { model.playback == Playback.PLAYING && model.page == pages - 1 }
        waitFor("the end", 90) { model.playback == Playback.STOPPED }
        assertEquals("sea.", wordText())
        ui { model.changeSpeed(1f) }
    }

    /** Touches the screen for real, moving in steps when there is somewhere to go. */
    private fun touch(from: Pair<Float, Float>, to: Pair<Float, Float> = from) {
        val automation = InstrumentationRegistry.getInstrumentation().uiAutomation
        val began = SystemClock.uptimeMillis()
        fun send(action: Int, x: Float, y: Float) {
            val event = MotionEvent.obtain(began, SystemClock.uptimeMillis(), action, x, y, 0)
            event.source = InputDevice.SOURCE_TOUCHSCREEN
            automation.injectInputEvent(event, true)
            event.recycle()
        }
        send(MotionEvent.ACTION_DOWN, from.first, from.second)
        if (to != from) {
            for (n in 1..12) {
                Thread.sleep(16)
                val share = n / 12f
                send(
                    MotionEvent.ACTION_MOVE,
                    from.first + (to.first - from.first) * share,
                    from.second + (to.second - from.second) * share,
                )
            }
        }
        Thread.sleep(40)
        send(MotionEvent.ACTION_UP, to.first, to.second)
    }

    @Test
    fun touchWorksOnThePageThatIsShown() {
        waitFor("a voice") { model.voice != null }
        val instrumentation = InstrumentationRegistry.getInstrumentation()
        val activity = instrumentation.startActivitySync(
            Intent(app, MainActivity::class.java).addFlags(Intent.FLAG_ACTIVITY_NEW_TASK),
        )
        try {
            val screen = app.resources.displayMetrics
            val middle = screen.widthPixels / 2f
            val height = screen.heightPixels.toFloat()
            runBlocking { delay(2500) }

            // A swipe to the left turns the page.
            touch(screen.widthPixels * 0.85f to height * 0.4f, screen.widthPixels * 0.15f to height * 0.41f)
            waitFor("page two") { model.page == 1 }
            runBlocking { delay(1500) }

            // A tap reads from the word under it, on this page and not on the first one.
            for (share in listOf(0.40f, 0.42f, 0.44f, 0.46f)) {
                if (model.word == null) touch(middle to height * share)
                runBlocking { delay(300) }
            }
            waitFor("a word to be chosen") { model.word != null }
            assertEquals(1, model.word!!.page)
            assertEquals(1, model.page)
            waitFor("reading") { model.playback == Playback.PLAYING }
            ui { model.stop() }
        } finally {
            instrumentation.runOnMainSync { activity.finish() }
        }
    }

    @Test
    fun wrongFilesAreExplained() {
        val file = File(app.cacheDir, "film.mp4").apply { writeText("not a document") }
        ui {
            model.message = null
            model.openUri(Uri.fromFile(file))
        }
        waitFor("an explanation") { model.message?.contains("cannot be opened") == true }
        assertNull(model.passwordFor)
    }

    @Test
    fun theAppCannotUseTheInternet() {
        val asked = app.packageManager.getPackageInfo(app.packageName, 4096).requestedPermissions!!.toList()
        assumeTrue(asked.isNotEmpty())
        assertTrue("$asked", asked.none { it == "android.permission.INTERNET" })
    }
}
