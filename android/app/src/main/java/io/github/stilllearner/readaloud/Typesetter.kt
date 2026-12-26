package io.github.stilllearner.readaloud

import android.graphics.BitmapFactory
import android.graphics.Color
import android.graphics.Typeface
import android.graphics.drawable.BitmapDrawable
import android.graphics.drawable.ColorDrawable
import android.graphics.pdf.PdfDocument
import android.text.Html
import android.text.StaticLayout
import android.text.TextPaint
import android.util.Base64
import java.io.File

private const val PAGE_WIDTH = 482 // points, a comfortable book page
private const val PAGE_HEIGHT = 680
private const val MARGIN = 56 // must match PAGE_MARGIN in convert.py

/** Turn HTML into PDF pages, so that every format is shown and read in the same way. */
fun typeset(markup: String, pictures: Map<String, String>, target: String) {
    val width = PAGE_WIDTH - 2 * MARGIN
    val height = PAGE_HEIGHT - 2 * MARGIN
    val images = Html.ImageGetter { source ->
        val bitmap = pictures[source]?.let(BitmapFactory::decodeFile)
            ?: source?.takeIf { it.startsWith("data:image") }?.let {
                runCatching {
                    val bytes = Base64.decode(it.substringAfter("base64,"), Base64.DEFAULT)
                    BitmapFactory.decodeByteArray(bytes, 0, bytes.size)
                }.getOrNull()
            }
        if (bitmap == null) {
            ColorDrawable(Color.TRANSPARENT)
        } else {
            val shrink = minOf(1f, width / bitmap.width.toFloat(), height * 0.8f / bitmap.height)
            @Suppress("DEPRECATION")
            BitmapDrawable(bitmap).apply {
                setBounds(0, 0, (bitmap.width * shrink).toInt(), (bitmap.height * shrink).toInt())
            }
        }
    }
    val text = Html.fromHtml(markup, Html.FROM_HTML_MODE_LEGACY, images, null).trimEnd()
    val paint = TextPaint(TextPaint.ANTI_ALIAS_FLAG or TextPaint.LINEAR_TEXT_FLAG).apply {
        textSize = 13f
        typeface = Typeface.SERIF
        color = Color.BLACK
    }
    val layout = StaticLayout.Builder.obtain(text, 0, text.length, paint, width)
        .setLineSpacing(0f, 1.25f)
        .build()

    val pdf = PdfDocument()
    var line = 0
    var number = 1
    while (line < layout.lineCount) {
        val top = layout.getLineTop(line)
        var end = line
        while (end < layout.lineCount && layout.getLineBottom(end) - top <= height) end++
        if (end == line) end++ // one line taller than the page
        val page = pdf.startPage(PdfDocument.PageInfo.Builder(PAGE_WIDTH, PAGE_HEIGHT, number++).create())
        page.canvas.apply {
            translate(MARGIN.toFloat(), MARGIN.toFloat())
            clipRect(0, 0, width, layout.getLineBottom(end - 1) - top)
            translate(0f, -top.toFloat())
            layout.draw(this)
        }
        pdf.finishPage(page)
        line = end
    }
    File(target).outputStream().use(pdf::writeTo)
    pdf.close()
}

private fun CharSequence.trimEnd(): CharSequence {
    var end = length
    while (end > 0 && this[end - 1].isWhitespace()) end--
    return subSequence(0, end)
}
