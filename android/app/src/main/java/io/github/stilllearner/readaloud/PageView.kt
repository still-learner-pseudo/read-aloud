package io.github.stilllearner.readaloud

import android.graphics.Bitmap
import android.graphics.RectF
import android.os.SystemClock
import androidx.compose.animation.core.Animatable
import androidx.compose.animation.core.exponentialDecay
import androidx.compose.animation.core.tween
import androidx.compose.foundation.Canvas
import androidx.compose.foundation.background
import androidx.compose.foundation.gestures.awaitEachGesture
import androidx.compose.foundation.gestures.awaitFirstDown
import androidx.compose.foundation.gestures.calculateCentroid
import androidx.compose.foundation.gestures.calculatePan
import androidx.compose.foundation.gestures.calculateZoom
import androidx.compose.foundation.layout.BoxWithConstraints
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableFloatStateOf
import androidx.compose.runtime.mutableLongStateOf
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberCoroutineScope
import androidx.compose.runtime.rememberUpdatedState
import androidx.compose.runtime.setValue
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clipToBounds
import androidx.compose.ui.geometry.CornerRadius
import androidx.compose.ui.geometry.Offset
import androidx.compose.ui.geometry.Rect
import androidx.compose.ui.geometry.Size
import androidx.compose.ui.graphics.BlendMode
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.PathEffect
import androidx.compose.ui.graphics.Path
import androidx.compose.ui.graphics.StrokeCap
import androidx.compose.ui.graphics.asImageBitmap
import androidx.compose.ui.graphics.drawscope.DrawScope
import androidx.compose.ui.graphics.drawscope.clipRect
import androidx.compose.ui.input.pointer.pointerInput
import androidx.compose.ui.input.pointer.positionChanged
import androidx.compose.ui.input.pointer.util.VelocityTracker
import androidx.compose.ui.platform.LocalDensity
import androidx.compose.ui.semantics.contentDescription
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.unit.IntOffset
import androidx.compose.ui.unit.IntSize
import kotlin.math.abs
import kotlin.math.max
import kotlin.math.min
import kotlin.math.roundToInt
import kotlinx.coroutines.launch

private val WORD = Color(0xFFFFCF33)
private val SENTENCE = Color(0xFFFFF3C2)
private val GUIDE = Color(0xFFB3372F)
private val RIBBON = Color(0xFF2349A8)
private const val HANDS_OFF = 4000L // milliseconds to leave the page alone after a scroll
private const val MAX_MARGIN = 0.45f

/** How the page is placed on the screen: [scale] pixels per point, and the page's corner. */
private class Placement(val scale: Float, val left: Float, val top: Float) {
    fun toView(r: RectF) = Rect(
        left + r.left * scale, top + r.top * scale, left + r.right * scale, top + r.bottom * scale,
    )

    fun toPage(p: Offset) = Offset((p.x - left) / scale, (p.y - top) / scale)
}

@Composable
fun PageView(model: ReaderModel, desk: Color, modifier: Modifier = Modifier) {
    val document = model.document ?: return
    val page = model.page
    val text = model.text
    val (pageWidth, pageHeight) = document.sizes[page]
    val density = LocalDensity.current.density
    val scope = rememberCoroutineScope()

    BoxWithConstraints(
        modifier.fillMaxSize().clipToBounds().background(desk)
            .semantics { contentDescription = "Page ${page + 1} of ${document.sizes.size}" },
    ) {
        val width = constraints.maxWidth.toFloat()
        val height = constraints.maxHeight.toFloat()
        var zoom by remember { mutableFloatStateOf(1f) }
        val x = remember { Animatable(0f) }
        val y = remember { Animatable(0f) }
        var handsOffUntil by remember { mutableLongStateOf(0L) }
        var placedPage by remember { mutableStateOf(-1) }
        var guides by remember { mutableStateOf(model.options.top to model.options.bottom) }
        LaunchedEffect(model.options) { guides = model.options.top to model.options.bottom }
        var dragging by remember { mutableStateOf<String?>(null) }

        // On a phone the margins of the paper are cut away, which makes the text larger.
        val narrow = width / density < 600
        val (from, to) = remember(text, narrow) {
            val rects = text.words.flatMap { it.rects }
            if (narrow && text.words.size > 40) {
                val left = max(0f, rects.minOf { it.left } - 12)
                left to min(pageWidth, rects.maxOf { it.right } + 12)
            } else {
                0f to pageWidth
            }
        }
        val gap = if (narrow) 0f else 16 * density
        val fitWidth = (width - 2 * gap) / (to - from)
        val fitPage = (height - 2 * gap) / pageHeight
        val base = when {
            narrow -> fitWidth
            fitPage in 1.3f * density..fitWidth -> fitPage
            else -> min(fitWidth, 1.75f * density)
        }
        val scale = base * zoom
        val fullWidth = pageWidth * scale
        val fullHeight = pageHeight * scale
        val scrolls = fullHeight + 2 * gap > height

        // Offsets are the position of the page's top left corner on the screen.
        fun limitX(value: Float): Float {
            if (fullWidth <= width) return (width - fullWidth) / 2
            return value.coerceIn(width - fullWidth - gap, gap)
        }

        fun limitY(value: Float): Float {
            if (!scrolls) return (height - fullHeight) / 2
            // Leave room to centre the first and the last line of the page.
            val spare = if (model.word != null) height / 2 else 0f
            return value.coerceIn(height - fullHeight - gap - spare, gap + spare)
        }

        val homeX = if (fullWidth <= width) (width - fullWidth) / 2 else gap - from * scale
        val place = Placement(scale, x.value, y.value)
        val word = model.word?.takeIf { it.page == page }?.let { text.words.getOrNull(it.index) }

        LaunchedEffect(page, base, width, height) {
            val fresh = placedPage != page
            x.snapTo(limitX(if (zoom == 1f || fresh) homeX else x.value))
            if (fresh && word == null) y.snapTo(limitY(gap))
            if (fresh) handsOffUntil = 0
        }

        // Keep the spoken line in the middle: the page moves, the eyes do not.
        LaunchedEffect(word, scale, width, height) {
            val rect = word?.rects?.first() ?: return@LaunchedEffect
            val target = limitY(height / 2 - rect.centerY() * scale)
            val fresh = placedPage != page
            placedPage = page
            if (!fresh && SystemClock.uptimeMillis() < handsOffUntil) return@LaunchedEffect
            if (fresh) {
                y.snapTo(target)
            } else if (abs(target - y.heading()) > 0.5f * rect.height() * scale) {
                // Not started from this effect: the next word would cut the movement short.
                scope.launch { y.animateTo(target, tween(320)) }
            }
            val left = x.heading() + rect.left * scale
            val right = x.heading() + rect.right * scale
            if (left < 0 || right > width) {
                scope.launch { x.animateTo(limitX(width / 2 - rect.centerX() * scale), tween(320)) }
            }
        }

        // Very large zooms are drawn from a picture of limited size.
        val wanted = min(scale, 4000f / max(pageWidth, pageHeight))
        var picture by remember { mutableStateOf<Pair<Int, Bitmap>?>(null) }
        LaunchedEffect(page, wanted) {
            if (picture?.first == page) kotlinx.coroutines.delay(150) // wait for a pinch to end
            picture = page to model.render(page, wanted)
        }

        fun wordAt(p: Offset): Int {
            val q = place.toPage(p)
            var best = -1
            var distance = 14f * density / scale
            text.words.forEachIndexed { n, item ->
                for (r in item.rects) {
                    val dx = maxOf(r.left - q.x, 0f, q.x - r.right)
                    val dy = maxOf(r.top - q.y, 0f, q.y - r.bottom)
                    if (dx + dy < distance) {
                        distance = dx + dy
                        best = n
                    }
                }
            }
            return best
        }

        fun tapped(p: Offset) {
            val n = wordAt(p)
            handsOffUntil = 0
            if (n >= 0) return model.readFrom(page, WordRef(page, n))
            val q = place.toPage(p)
            val region = text.skipped.find { it.rect.contains(q.x, q.y) }
            if (region != null) {
                model.message = "This ${region.kind} is set to be left unread. See the options."
            } else if (q.y < guides.first * pageHeight || q.y > (1 - guides.second) * pageHeight) {
                model.message = "This part is skipped. Drag the dotted line to change that."
            }
        }

        fun guideAt(p: Offset): String? {
            val reach = 26 * density
            for (which in listOf("top", "bottom")) {
                if ((p - grip(which, place, guides, pageWidth, pageHeight, width, density)).getDistance() < reach) {
                    return which
                }
            }
            return null
        }

        // These must be lambdas. References to a local function count as equal even when
        // they belong to different pages, so the state would never be updated.
        val onTap by rememberUpdatedState { p: Offset -> tapped(p) }
        val findGuide by rememberUpdatedState { p: Offset -> guideAt(p) }
        val keepX by rememberUpdatedState { value: Float -> limitX(value) }
        val keepY by rememberUpdatedState { value: Float -> limitY(value) }
        val placeNow by rememberUpdatedState(place)
        val pageNow by rememberUpdatedState(page)
        val fixedAcross by rememberUpdatedState(zoom <= 1.02f)

        Canvas(
            Modifier.fillMaxSize().pointerInput(document.key) {
                awaitEachGesture {
                    val down = awaitFirstDown()
                    val guide = findGuide(down.position)
                    if (guide != null) {
                        dragging = guide
                        down.consume()
                        while (true) {
                            val change = awaitPointerEvent().changes.first()
                            val share = placeNow.toPage(change.position).y / document.sizes[pageNow].second
                            val value = (if (guide == "top") share else 1 - share)
                                .coerceIn(0f, MAX_MARGIN).let { if (it < 0.004f) 0f else it }
                            guides = if (guide == "top") value to guides.second else guides.first to value
                            change.consume()
                            if (!change.pressed) break
                        }
                        dragging = null
                        model.changeMargins(guides.first, guides.second)
                        return@awaitEachGesture
                    }
                    scope.launch {
                        x.stop()
                        y.stop()
                    }
                    val tracker = VelocityTracker()
                    var travel = Offset.Zero
                    var moved = false
                    var pinched = false
                    while (true) {
                        val event = awaitPointerEvent()
                        val pan = event.calculatePan()
                        val change = event.calculateZoom()
                        travel += pan
                        if (event.changes.count { it.pressed } > 1) pinched = true
                        if (!moved && (travel.getDistance() > viewConfiguration.touchSlop || pinched)) {
                            moved = true
                        }
                        if (moved) {
                            handsOffUntil = SystemClock.uptimeMillis() + HANDS_OFF
                            tracker.addPosition(event.changes.first().uptimeMillis, event.changes.first().position)
                            val centre = event.calculateCentroid(useCurrent = true)
                            val before = zoom
                            if (change != 1f) zoom = (zoom * change).coerceIn(0.7f, 5f)
                            val grow = zoom / before
                            val nextX = if (centre.isSpecified()) centre.x - (centre.x - x.value) * grow else x.value
                            val nextY = if (centre.isSpecified()) centre.y - (centre.y - y.value) * grow else y.value
                            scope.launch {
                                if (!fixedAcross || pinched) x.snapTo(keepX(nextX + pan.x))
                                y.snapTo(keepY(nextY + pan.y))
                            }
                            event.changes.forEach { if (it.positionChanged()) it.consume() }
                        }
                        if (event.changes.none { it.pressed }) break
                    }
                    when {
                        !moved -> onTap(down.position)
                        pinched -> Unit
                        fixedAcross && abs(travel.x) > 64 * density && abs(travel.x) > 1.6f * abs(travel.y) ->
                            model.turnTo(pageNow + if (travel.x < 0) 1 else -1)
                        else -> {
                            val speed = runCatching { tracker.calculateVelocity().y }.getOrDefault(0f)
                            scope.launch {
                                y.updateBounds(keepY(-1e7f), keepY(1e7f))
                                y.animateDecay(speed, exponentialDecay())
                                y.updateBounds(null, null)
                            }
                        }
                    }
                }
            },
        ) {
            val area = Rect(place.left, place.top, place.left + fullWidth, place.top + fullHeight)
            drawRect(Color.White, area.topLeft, area.size)
            picture?.takeIf { it.first == page }?.let {
                drawImage(
                    it.second.asImageBitmap(),
                    dstOffset = IntOffset(area.left.roundToInt(), area.top.roundToInt()),
                    dstSize = IntSize(area.width.roundToInt(), area.height.roundToInt()),
                )
            }
            for (region in text.skipped) {
                val r = place.toView(region.rect)
                drawRect(Color(0xFFECEEF1), r.topLeft, r.size, blendMode = BlendMode.Multiply)
            }
            for (line in sentenceLines(model.sentence, page, text)) mark(place.toView(line), SENTENCE, density)
            word?.rects?.forEach { mark(place.toView(it), WORD, density) }
            drawGuides(place, area, guides, dragging, pageWidth, pageHeight, density)
            for (bookmark in model.bookmarks) {
                if (bookmark.page != page) continue
                val top = area.top + bookmark.y * scale
                val left = max(area.left, 0f)
                val ribbon = Path().apply {
                    moveTo(left, top - 6 * density)
                    lineTo(left + 14 * density, top - 6 * density)
                    lineTo(left + 9 * density, top)
                    lineTo(left + 14 * density, top + 6 * density)
                    lineTo(left, top + 6 * density)
                    close()
                }
                drawPath(ribbon, RIBBON)
            }
        }
    }
}

/** Where a movement will end, or the present place if nothing is moving. */
private fun Animatable<Float, *>.heading() = if (isRunning) targetValue else value

private fun Offset.isSpecified() = x.isFinite() && y.isFinite()

private fun DrawScope.mark(r: Rect, color: Color, density: Float) {
    val pad = 1.5f * density
    drawRoundRect(
        color, Offset(r.left - pad, r.top - pad / 2), Size(r.width + 2 * pad, r.height + pad),
        CornerRadius(3 * density), blendMode = BlendMode.Multiply,
    )
}

/** Join the words of the sentence into one strip per line. */
private fun sentenceLines(sentence: Sentence?, page: Int, text: PageText): List<RectF> {
    val lines = ArrayList<RectF>()
    for (ref in sentence?.words.orEmpty()) {
        if (ref.page != page) continue
        for (r in text.words.getOrNull(ref.index)?.rects.orEmpty()) {
            val last = lines.lastOrNull()
            val near = last != null && abs(last.centerY() - r.centerY()) < 0.5f * r.height() &&
                r.left >= last.left && r.left - last.right < 2 * r.height()
            if (near) last!!.union(r) else lines.add(RectF(r))
        }
    }
    return lines
}

private fun grip(
    which: String, place: Placement, guides: Pair<Float, Float>,
    pageWidth: Float, pageHeight: Float, width: Float, density: Float,
): Offset {
    val share = if (which == "top") guides.first else 1 - guides.second
    val right = min(place.left + pageWidth * place.scale, width)
    return Offset(right - 34 * density, place.top + share * pageHeight * place.scale)
}

private fun DrawScope.drawGuides(
    place: Placement, area: Rect, guides: Pair<Float, Float>, dragging: String?,
    pageWidth: Float, pageHeight: Float, density: Float,
) {
    for (which in listOf("top", "bottom")) {
        val share = if (which == "top") guides.first else guides.second
        val centre = grip(which, place, guides, pageWidth, pageHeight, size.width, density)
        if (share > 0) {
            val band = if (which == "top") {
                Rect(area.left, area.top, area.right, centre.y)
            } else {
                Rect(area.left, centre.y, area.right, area.bottom)
            }
            drawRect(Color(0x3C78808C), band.topLeft, band.size)
            clipRect(band.left, band.top, band.right, band.bottom) {
                var start = band.left - band.height
                while (start < band.right) {
                    drawLine(
                        Color(0x325A626E), Offset(start, band.bottom),
                        Offset(start + band.height, band.top), density,
                    )
                    start += 8 * density
                }
            }
        }
        if (share > 0 || dragging == which) {
            drawLine(
                GUIDE, Offset(area.left, centre.y), Offset(area.right, centre.y),
                (if (dragging == which) 3 else 2) * density, StrokeCap.Round,
                PathEffect.dashPathEffect(floatArrayOf(0.1f, 6 * density)),
            )
        }
        val half = Size(18 * density, 9 * density)
        drawRoundRect(
            GUIDE, Offset(centre.x - half.width, centre.y - half.height),
            Size(2 * half.width, 2 * half.height), CornerRadius(9 * density),
        )
        for (dy in listOf(-2.5f, 2.5f)) {
            drawLine(
                Color.White, Offset(centre.x - 7 * density, centre.y + dy * density),
                Offset(centre.x + 7 * density, centre.y + dy * density), 1.5f * density,
            )
        }
    }
}
