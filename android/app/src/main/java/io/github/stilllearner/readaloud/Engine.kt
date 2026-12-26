package io.github.stilllearner.readaloud

import android.content.Context
import android.graphics.Bitmap
import android.graphics.RectF
import com.chaquo.python.PyObject
import com.chaquo.python.Python
import com.chaquo.python.android.AndroidPlatform
import java.nio.ByteBuffer
import java.util.concurrent.Executors
import kotlinx.coroutines.asCoroutineDispatcher
import kotlinx.coroutines.withContext
import org.json.JSONArray
import org.json.JSONObject

/** A problem whose message can be shown to the user. */
class ReaderException(message: String, val passwordNeeded: Boolean = false) : Exception(message)

data class PageWord(val text: String, val rects: List<RectF>)

data class SkippedRegion(val kind: String, val rect: RectF)

data class PageText(val words: List<PageWord>, val skipped: List<SkippedRegion>)

/** A word by page and by its number among the words read on that page. */
data class WordRef(val page: Int, val index: Int)

data class Sentence(
    val text: String,
    val words: List<WordRef>,
    /** Where each word begins in [text], or -1 for a word that is not spoken. */
    val starts: IntArray,
    val endsParagraph: Boolean,
)

data class Bookmark(val page: Int, val x: Float, val y: Float, val text: String)

data class Options(
    val top: Float = 0f,
    val bottom: Float = 0f,
    val skip: Set<String> = emptySet(),
    val citations: Boolean = true,
)

data class RecentDocument(val key: String, val name: String, val page: Int)

data class OpenDocument(
    val key: String,
    val name: String,
    val sizes: List<Pair<Float, Float>>,
    val hasText: Boolean,
    val foundMargins: Boolean,
    val first: Int,
    val last: Int,
    val position: Bookmark?,
    val options: Options,
    val bookmarks: List<Bookmark>,
)

/** The reading engine shared with the desktop program. It is written in Python. */
class Engine(private val context: Context) {
    // PDFium is not thread safe, so all calls are made from one thread.
    private val thread = Executors.newSingleThreadExecutor().asCoroutineDispatcher()

    private val bridge: PyObject by lazy {
        if (!Python.isStarted()) Python.start(AndroidPlatform(context))
        Python.getInstance().getModule("bridge").also {
            it.callAttr("start", context.filesDir.absolutePath)
        }
    }

    private suspend fun <T> run(block: (PyObject) -> T): T = withContext(thread) { block(bridge) }

    private fun check(answer: PyObject): JSONObject {
        val json = JSONObject(answer.toString())
        if (!json.getBoolean("ok")) {
            throw ReaderException(json.getString("error"), json.optBoolean("password"))
        }
        return json
    }

    suspend fun recent(): List<RecentDocument> = run {
        JSONArray(it.callAttr("recent").toString()).objects().map { item ->
            RecentDocument(item.getString("key"), item.getString("name"), item.getInt("page"))
        }
    }

    suspend fun add(path: String, name: String): String =
        run { check(it.callAttr("add_document", path, name)).getString("key") }

    suspend fun forget(key: String) {
        run { it.callAttr("forget", key) }
    }

    /** Typeset the document into a PDF if it is not one already. */
    suspend fun prepare(key: String) = run {
        val job = check(it.callAttr("needs_typesetting", key))
        if (!job.isNull("html")) {
            val pictures = job.getJSONObject("pictures")
            val files = pictures.keys().asSequence().associateWith(pictures::getString)
            typeset(job.getString("html"), files, job.getString("target") + ".part")
            check(it.callAttr("typeset_done", key))
        }
    }

    suspend fun open(key: String, password: String?): OpenDocument = run {
        val json = check(it.callAttr("open_document", key, password))
        OpenDocument(
            key = key,
            name = json.getString("name"),
            sizes = json.getJSONArray("sizes").arrays().map { s -> s.float(0) to s.float(1) },
            hasText = json.getBoolean("has_text"),
            foundMargins = json.getBoolean("found_margins"),
            first = json.getInt("first"),
            last = json.getInt("last"),
            position = json.optJSONObject("position")?.let(::bookmark),
            options = options(json.getJSONObject("options")),
            bookmarks = bookmarks(json.getJSONArray("bookmarks")),
        )
    }

    suspend fun render(page: Int, scale: Float): Bitmap = run {
        val (data, width, height) = it.callAttr("render", page, scale).asList()
        Bitmap.createBitmap(width.toInt(), height.toInt(), Bitmap.Config.ARGB_8888).apply {
            copyPixelsFromBuffer(ByteBuffer.wrap(data.toJava(ByteArray::class.java)))
            setHasAlpha(false)
        }
    }

    suspend fun pageText(page: Int): PageText = run {
        val json = JSONObject(it.callAttr("page_text", page).toString())
        PageText(
            json.getJSONArray("words").arrays().map { word ->
                PageWord(word.getString(0), word.getJSONArray(1).arrays().map(::rect))
            },
            json.getJSONArray("skipped").arrays().map { region ->
                SkippedRegion(region.getString(0), rect(region.getJSONArray(1)))
            },
        )
    }

    suspend fun sentences(page: Int, last: Int, resumed: Boolean): List<Sentence> = run {
        JSONArray(it.callAttr("sentences", page, last, resumed).toString()).objects().map { s ->
            val starts = s.getJSONArray("starts")
            Sentence(
                s.getString("text"),
                s.getJSONArray("words").arrays().map { w -> WordRef(w.getInt(0), w.getInt(1)) },
                IntArray(starts.length(), starts::getInt),
                s.getBoolean("end"),
            )
        }
    }

    suspend fun nearestWord(place: Bookmark): WordRef? = run {
        val index = it.callAttr("nearest_word", place.page, place.x, place.y).toInt()
        if (index < 0) null else WordRef(place.page, index)
    }

    suspend fun setMargins(top: Float, bottom: Float): Options =
        run { options(JSONObject(it.callAttr("set_margins", top, bottom).toString())) }

    suspend fun findMargins(): Options =
        run { options(JSONObject(it.callAttr("find_margins").toString())) }

    suspend fun setSkip(kinds: Set<String>, citations: Boolean): Options = run {
        options(JSONObject(it.callAttr("set_skip", kinds.joinToString(","), citations).toString()))
    }

    suspend fun setRange(first: Int, last: Int) {
        run { it.callAttr("set_range", first, last) }
    }

    suspend fun savePosition(page: Int, word: Int) {
        run { it.callAttr("save_position", page, word) }
    }

    /** Returns whether it was new, and all bookmarks. */
    suspend fun addBookmark(page: Int, word: Int): Pair<Boolean, List<Bookmark>> = run {
        val json = JSONObject(it.callAttr("add_bookmark", page, word).toString())
        json.getBoolean("added") to bookmarks(json.getJSONArray("bookmarks"))
    }

    suspend fun removeBookmark(index: Int): List<Bookmark> = run {
        bookmarks(
            JSONObject(it.callAttr("remove_bookmark", index).toString()).getJSONArray("bookmarks"),
        )
    }

    private fun options(json: JSONObject) = Options(
        json.getDouble("top").toFloat(),
        json.getDouble("bottom").toFloat(),
        json.getJSONArray("skip").let { a -> (0 until a.length()).map(a::getString).toSet() },
        json.getBoolean("citations"),
    )

    private fun bookmarks(json: JSONArray) = json.objects().map(::bookmark)

    private fun bookmark(json: JSONObject) = Bookmark(
        json.getInt("page"),
        json.getDouble("x").toFloat(),
        json.getDouble("y").toFloat(),
        json.optString("text"),
    )

    private fun rect(a: JSONArray) = RectF(a.float(0), a.float(1), a.float(2), a.float(3))
}

private fun JSONArray.float(n: Int) = getDouble(n).toFloat()

private fun JSONArray.objects() = (0 until length()).map(::getJSONObject)

private fun JSONArray.arrays() = (0 until length()).map(::getJSONArray)
