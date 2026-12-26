package io.github.stilllearner.readaloud

import android.Manifest
import android.content.Intent
import android.content.res.Configuration
import android.net.Uri
import android.os.Build
import android.os.Bundle
import android.view.KeyEvent
import android.view.WindowManager
import androidx.activity.ComponentActivity
import androidx.activity.compose.BackHandler
import androidx.activity.compose.rememberLauncherForActivityResult
import androidx.activity.compose.setContent
import androidx.activity.enableEdgeToEdge
import androidx.activity.result.contract.ActivityResultContracts
import androidx.compose.foundation.background
import androidx.compose.foundation.isSystemInDarkTheme
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.BoxWithConstraints
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.WindowInsets
import androidx.compose.foundation.layout.fillMaxHeight
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.safeDrawing
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.layout.widthIn
import androidx.compose.foundation.layout.windowInsetsPadding
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.items
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.foundation.text.KeyboardActions
import androidx.compose.foundation.text.KeyboardOptions
import androidx.compose.foundation.verticalScroll
import androidx.compose.material3.AlertDialog
import androidx.compose.material3.Button
import androidx.compose.material3.CircularProgressIndicator
import androidx.compose.material3.ExperimentalMaterial3Api
import androidx.compose.material3.FilledIconButton
import androidx.compose.material3.HorizontalDivider
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.material3.LinearProgressIndicator
import androidx.compose.material3.ListItem
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.ModalBottomSheet
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.Slider
import androidx.compose.material3.SnackbarDuration
import androidx.compose.material3.SnackbarHost
import androidx.compose.material3.SnackbarHostState
import androidx.compose.material3.Surface
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.material3.VerticalDivider
import androidx.compose.material3.darkColorScheme
import androidx.compose.material3.lightColorScheme
import androidx.compose.material3.rememberModalBottomSheetState
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.res.painterResource
import androidx.compose.ui.semantics.contentDescription
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.text.input.ImeAction
import androidx.compose.ui.text.input.KeyboardType
import androidx.compose.ui.text.input.PasswordVisualTransformation
import androidx.compose.ui.text.style.TextAlign
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp

class MainActivity : ComponentActivity() {
    private val model get() = (application as ReadAloudApp).model
    private val askToNotify =
        registerForActivityResult(ActivityResultContracts.RequestPermission()) {}

    override fun onCreate(savedInstanceState: Bundle?) {
        enableEdgeToEdge()
        super.onCreate(savedInstanceState)
        if (savedInstanceState == null) receive(intent)
        setContent { ReadAloudTheme { App(model, ::allowNotifications, ::keepScreenOn) } }
    }

    override fun onConfigurationChanged(newConfig: Configuration) {
        super.onConfigurationChanged(newConfig)
        enableEdgeToEdge() // the bars at the screen's edges follow light and dark mode
    }

    override fun onNewIntent(intent: Intent) {
        super.onNewIntent(intent)
        receive(intent)
    }

    private fun receive(intent: Intent?) {
        val uri = when (intent?.action) {
            Intent.ACTION_VIEW -> intent.data
            Intent.ACTION_SEND ->
                @Suppress("DEPRECATION")
                intent.getParcelableExtra(Intent.EXTRA_STREAM) as? Uri
            else -> null
        }
        uri?.let(model::openUri)
    }

    /** Needed only to show the playback controls outside the app. */
    private fun allowNotifications() {
        if (Build.VERSION.SDK_INT >= 33) askToNotify.launch(Manifest.permission.POST_NOTIFICATIONS)
    }

    private fun keepScreenOn(on: Boolean) {
        val flag = WindowManager.LayoutParams.FLAG_KEEP_SCREEN_ON
        if (on) window.addFlags(flag) else window.clearFlags(flag)
    }

    override fun onKeyDown(keyCode: Int, event: KeyEvent): Boolean {
        if (model.document != null && event.repeatCount == 0) {
            when (keyCode) {
                KeyEvent.KEYCODE_SPACE, KeyEvent.KEYCODE_MEDIA_PLAY_PAUSE -> model.toggle()
                KeyEvent.KEYCODE_DPAD_LEFT -> model.step(-1)
                KeyEvent.KEYCODE_DPAD_RIGHT -> model.step(1)
                KeyEvent.KEYCODE_PAGE_UP -> model.turnTo(model.page - 1)
                KeyEvent.KEYCODE_PAGE_DOWN -> model.turnTo(model.page + 1)
                else -> return super.onKeyDown(keyCode, event)
            }
            return true
        }
        return super.onKeyDown(keyCode, event)
    }

    override fun onStop() {
        super.onStop()
        model.saveSoon()
    }
}

private val Light = lightColorScheme(
    primary = Color(0xFF2349A8), onPrimary = Color.White,
    primaryContainer = Color(0xFFDDE4F7), onPrimaryContainer = Color(0xFF14295E),
    secondary = Color(0xFF2349A8), secondaryContainer = Color(0xFFCFD8EC), onSecondaryContainer = Color(0xFF14295E),
    background = Color(0xFFF8F9FB), onBackground = Color(0xFF1B2430),
    surface = Color(0xFFF8F9FB), onSurface = Color(0xFF1B2430),
    surfaceVariant = Color(0xFFDFE3E8), onSurfaceVariant = Color(0xFF566273),
    surfaceContainerLow = Color(0xFFF8F9FB), surfaceContainerHigh = Color.White,
    outline = Color(0xFF8390A0), outlineVariant = Color(0xFFCFD5DD),
    inverseSurface = Color(0xFF1B2430), inverseOnSurface = Color(0xFFF8F9FB),
)
private val Dark = darkColorScheme(
    primary = Color(0xFF9DB9FF), onPrimary = Color(0xFF10182B),
    primaryContainer = Color(0xFF2A3A62), onPrimaryContainer = Color(0xFFDDE4F7),
    secondary = Color(0xFF9DB9FF), secondaryContainer = Color(0xFF36435F), onSecondaryContainer = Color(0xFFDDE4F7),
    background = Color(0xFF1A1F26), onBackground = Color(0xFFE8ECF1),
    surface = Color(0xFF1A1F26), onSurface = Color(0xFFE8ECF1),
    surfaceVariant = Color(0xFF101317), onSurfaceVariant = Color(0xFFA3AFBD),
    surfaceContainerLow = Color(0xFF1A1F26), surfaceContainerHigh = Color(0xFF232A33),
    outline = Color(0xFF6C7988), outlineVariant = Color(0xFF36404C),
    inverseSurface = Color(0xFFE8ECF1), inverseOnSurface = Color(0xFF1A1F26),
)

@Composable
private fun ReadAloudTheme(content: @Composable () -> Unit) =
    MaterialTheme(if (isSystemInDarkTheme()) Dark else Light, content = content)

@Composable
fun Glyph(id: Int, description: String?) = Icon(painterResource(id), description, Modifier.size(24.dp))

fun speedText(speed: Float) = "%.2f".format(speed).trimEnd('0').trimEnd('.', ',') + "×"

@OptIn(ExperimentalMaterial3Api::class)
@Composable
private fun App(model: ReaderModel, allowNotifications: () -> Unit, keepScreenOn: (Boolean) -> Unit) {
    val notices = remember { SnackbarHostState() }
    LaunchedEffect(model.message) {
        model.message?.let {
            notices.currentSnackbarData?.dismiss()
            notices.showSnackbar(it, duration = SnackbarDuration.Short)
            model.message = null
        }
    }
    LaunchedEffect(model.isReading) { keepScreenOn(model.isReading) }
    val picker = rememberLauncherForActivityResult(ActivityResultContracts.OpenDocument()) {
        it?.let(model::openUri)
    }
    // Some file managers do not know the types of Markdown or EPUB files, so show them all.
    val open = { picker.launch(arrayOf("*/*")) }

    Surface(color = MaterialTheme.colorScheme.background) {
        BoxWithConstraints(Modifier.fillMaxSize().windowInsetsPadding(WindowInsets.safeDrawing)) {
            val beside = maxHeight >= 480.dp && (maxWidth >= 840.dp || (maxWidth >= 700.dp && maxWidth > maxHeight))
            val oneRow = maxWidth >= 600.dp
            if (model.document == null) {
                Home(model, open)
            } else {
                var showOptions by rememberSaveable { mutableStateOf(false) }
                BackHandler { if (showOptions && !beside) showOptions = false else model.close() }
                Row {
                    Column(Modifier.weight(1f)) {
                        TopBar(model, beside, showOptions) { showOptions = !showOptions }
                        Box(Modifier.weight(1f)) {
                            PageView(model, MaterialTheme.colorScheme.surfaceVariant)
                        }
                        Transport(model, oneRow, allowNotifications)
                    }
                    if (beside && showOptions) {
                        VerticalDivider()
                        OptionsPanel(
                            model,
                            Modifier.width(360.dp).fillMaxHeight().verticalScroll(rememberScrollState())
                                .padding(20.dp),
                        )
                    }
                }
                if (showOptions && !beside) {
                    ModalBottomSheet(
                        { showOptions = false },
                        sheetState = rememberModalBottomSheetState(),
                        containerColor = MaterialTheme.colorScheme.surface,
                    ) {
                        OptionsPanel(
                            model,
                            Modifier.verticalScroll(rememberScrollState()).padding(horizontal = 20.dp)
                                .padding(bottom = 28.dp),
                        )
                    }
                }
            }
            if (model.busy) LinearProgressIndicator(Modifier.align(Alignment.TopCenter).fillMaxWidth())
            SnackbarHost(
                notices,
                Modifier.align(Alignment.BottomCenter).padding(bottom = if (model.document == null) 8.dp else 130.dp)
                    .widthIn(max = 560.dp),
            )
        }
    }
    model.passwordFor?.let { PasswordDialog(it, model) }
}

@Composable
private fun Home(model: ReaderModel, open: () -> Unit) {
    var removing by remember { mutableStateOf<RecentDocument?>(null) }
    LazyColumn(
        Modifier.fillMaxSize(),
        horizontalAlignment = Alignment.CenterHorizontally,
        verticalArrangement = if (model.recent.isEmpty()) Arrangement.Center else Arrangement.Top,
    ) {
        item {
            Column(
                Modifier.widthIn(max = 560.dp).padding(28.dp),
                horizontalAlignment = Alignment.CenterHorizontally,
                verticalArrangement = Arrangement.spacedBy(16.dp),
            ) {
                Text(
                    "Open something to listen to",
                    style = MaterialTheme.typography.headlineMedium, textAlign = TextAlign.Center,
                )
                Text(
                    "PDF, Word, EPUB, text, Markdown, HTML, RTF and OpenDocument files work. " +
                        "They stay on this device.",
                    color = MaterialTheme.colorScheme.onSurfaceVariant, textAlign = TextAlign.Center,
                )
                Button(open, enabled = !model.busy) { Text("Choose a file") }
            }
        }
        if (model.recent.isNotEmpty()) {
            item {
                Text(
                    "Continue where you stopped", Modifier.widthIn(max = 560.dp).fillMaxWidth().padding(16.dp, 8.dp),
                    style = MaterialTheme.typography.titleMedium,
                )
            }
        }
        items(model.recent, { it.key }) { item ->
            ListItem(
                headlineContent = { Text(item.name, maxLines = 2, overflow = TextOverflow.Ellipsis) },
                supportingContent = { Text("Page ${item.page}") },
                trailingContent = {
                    IconButton({ removing = item }) { Glyph(R.drawable.ic_close, "Remove ${item.name}") }
                },
                modifier = Modifier.widthIn(max = 560.dp).clickableRow { model.openRecent(item.key) },
            )
        }
    }
    removing?.let { item ->
        AlertDialog(
            { removing = null },
            title = { Text("Remove from this list?") },
            text = { Text("The app's copy of ${item.name}, its bookmarks and your place are deleted. Your original file stays.") },
            confirmButton = {
                TextButton({
                    model.forget(item.key)
                    removing = null
                }) { Text("Remove") }
            },
            dismissButton = { TextButton({ removing = null }) { Text("Keep") } },
        )
    }
}

@Composable
private fun TopBar(model: ReaderModel, beside: Boolean, open: Boolean, toggleOptions: () -> Unit) {
    Row(Modifier.fillMaxWidth().padding(4.dp), verticalAlignment = Alignment.CenterVertically) {
        IconButton(model::close) { Glyph(R.drawable.ic_home, "Back to your documents") }
        Text(
            model.document?.name.orEmpty(), Modifier.weight(1f).padding(horizontal = 4.dp),
            maxLines = 1, overflow = TextOverflow.Ellipsis, style = MaterialTheme.typography.titleMedium,
        )
        IconButton(model::addBookmark) { Glyph(R.drawable.ic_bookmark, "Add a bookmark here") }
        IconButton(toggleOptions) {
            Glyph(R.drawable.ic_options, if (beside && open) "Hide options" else "Show options")
        }
    }
}

@Composable
private fun Transport(model: ReaderModel, oneRow: Boolean, allowNotifications: () -> Unit) {
    HorizontalDivider()
    val controls: @Composable () -> Unit = {
        Row(verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(8.dp)) {
            IconButton({ model.step(-1) }) { Glyph(R.drawable.ic_back, "Previous sentence") }
            FilledIconButton(
                {
                    allowNotifications()
                    model.toggle()
                },
                Modifier.size(60.dp), shape = CircleShape,
            ) {
                when (model.playback) {
                    Playback.PLAYING -> Glyph(R.drawable.ic_pause, "Pause")
                    Playback.LOADING -> CircularProgressIndicator(
                        Modifier.size(24.dp).semantics { contentDescription = "Preparing, tap to pause" },
                        MaterialTheme.colorScheme.onPrimary, strokeWidth = 2.5.dp,
                    )
                    else -> Glyph(R.drawable.ic_play, "Play")
                }
            }
            IconButton({ model.step(1) }) { Glyph(R.drawable.ic_forward, "Next sentence") }
        }
    }
    if (oneRow) {
        Row(Modifier.fillMaxWidth().padding(12.dp, 6.dp), verticalAlignment = Alignment.CenterVertically) {
            Box(Modifier.weight(1f)) { Pages(model) }
            controls()
            Box(Modifier.weight(1f), Alignment.CenterEnd) { Speed(model, Modifier.widthIn(max = 260.dp)) }
        }
    } else {
        Column(Modifier.fillMaxWidth().padding(12.dp, 4.dp, 12.dp, 10.dp)) {
            Speed(model, Modifier.fillMaxWidth())
            Row(Modifier.fillMaxWidth(), Arrangement.SpaceBetween, Alignment.CenterVertically) {
                IconButton({ model.turnTo(model.page - 1) }, enabled = model.page > 0) {
                    Glyph(R.drawable.ic_prev, "Previous page")
                }
                controls()
                IconButton(
                    { model.turnTo(model.page + 1) },
                    enabled = model.page + 1 < (model.document?.sizes?.size ?: 0),
                ) { Glyph(R.drawable.ic_next, "Next page") }
            }
            PageNumber(model, Modifier.align(Alignment.CenterHorizontally))
        }
    }
}

@Composable
private fun Pages(model: ReaderModel) = Row(verticalAlignment = Alignment.CenterVertically) {
    IconButton({ model.turnTo(model.page - 1) }, enabled = model.page > 0) {
        Glyph(R.drawable.ic_prev, "Previous page")
    }
    PageNumber(model)
    IconButton(
        { model.turnTo(model.page + 1) }, enabled = model.page + 1 < (model.document?.sizes?.size ?: 0),
    ) { Glyph(R.drawable.ic_next, "Next page") }
}

/** Shows the page number; tapping it lets you type another. */
@Composable
private fun PageNumber(model: ReaderModel, modifier: Modifier = Modifier) {
    var asking by remember { mutableStateOf(false) }
    val pages = model.document?.sizes?.size ?: 0
    TextButton({ asking = true }, modifier) { Text("Page ${model.page + 1} of $pages", maxLines = 1, softWrap = false) }
    if (asking) {
        var number by remember { mutableStateOf("") }
        val go = {
            number.toIntOrNull()?.let { model.turnTo(it.coerceIn(1, pages) - 1) }
            asking = false
        }
        AlertDialog(
            { asking = false },
            title = { Text("Go to page") },
            text = {
                OutlinedTextField(
                    number, { number = it.filter(Char::isDigit).take(6) }, singleLine = true,
                    label = { Text("1 to $pages") },
                    keyboardOptions = KeyboardOptions(keyboardType = KeyboardType.Number, imeAction = ImeAction.Go),
                    keyboardActions = KeyboardActions(onGo = { go() }),
                )
            },
            confirmButton = { TextButton(go) { Text("Go") } },
            dismissButton = { TextButton({ asking = false }) { Text("Cancel") } },
        )
    }
}

@Composable
private fun Speed(model: ReaderModel, modifier: Modifier) =
    Row(modifier, verticalAlignment = Alignment.CenterVertically) {
        Text(speedText(model.speed), Modifier.width(56.dp), style = MaterialTheme.typography.titleMedium)
        Slider(
            model.speed, model::changeSpeed, Modifier.weight(1f).semantics { contentDescription = "Reading speed" },
            valueRange = MIN_SPEED..MAX_SPEED,
        )
    }

@Composable
private fun PasswordDialog(key: String, model: ReaderModel) {
    var password by remember { mutableStateOf("") }
    AlertDialog(
        model::cancelPassword,
        title = { Text("This document is locked") },
        text = {
            OutlinedTextField(
                password, { password = it }, singleLine = true, label = { Text("Password") },
                visualTransformation = PasswordVisualTransformation(),
                keyboardOptions = KeyboardOptions(keyboardType = KeyboardType.Password),
            )
        },
        confirmButton = { TextButton({ model.openRecent(key, password) }) { Text("Open") } },
        dismissButton = { TextButton(model::cancelPassword) { Text("Cancel") } },
    )
}
