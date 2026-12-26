package io.github.stilllearner.readaloud

import android.content.Intent
import android.speech.tts.TextToSpeech
import android.speech.tts.Voice
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.heightIn
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.items
import androidx.compose.foundation.selection.toggleable
import androidx.compose.foundation.text.KeyboardActions
import androidx.compose.foundation.text.KeyboardOptions
import androidx.compose.material3.AlertDialog
import androidx.compose.material3.Checkbox
import androidx.compose.material3.DropdownMenu
import androidx.compose.material3.DropdownMenuItem
import androidx.compose.material3.IconButton
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.OutlinedButton
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.RadioButton
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.focus.onFocusChanged
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.platform.LocalFocusManager
import androidx.compose.ui.semantics.Role
import androidx.compose.ui.text.input.ImeAction
import androidx.compose.ui.text.input.KeyboardType
import androidx.compose.ui.unit.dp
import java.util.Locale
import kotlin.math.roundToInt

private val SKIPS = listOf(
    "figure" to "Text inside figures",
    "table" to "Tables",
    "code" to "Program code",
    "contents" to "Contents lists",
    "references" to "Bibliography",
    "note" to "Boxes such as “Did you know?”",
)

fun Modifier.clickableRow(action: () -> Unit) = clickable(role = Role.Button, onClick = action)

@Composable
fun OptionsPanel(model: ReaderModel, modifier: Modifier) = Column(modifier, Arrangement.spacedBy(8.dp)) {
    val pages = model.document?.sizes?.size ?: 1

    Heading("Voice")
    var choosing by remember { mutableStateOf(false) }
    OutlinedButton({ choosing = true }, Modifier.fillMaxWidth()) {
        Text(model.voice?.locale?.displayName ?: "Choose a voice")
    }
    if (choosing) VoiceDialog(model) { choosing = false }

    Heading("Pages to read")
    Row(horizontalArrangement = Arrangement.spacedBy(12.dp)) {
        NumberField("From", model.first, Modifier.weight(1f)) { model.changeRange(it, maxOf(it, model.last)) }
        NumberField("To", model.last, Modifier.weight(1f)) { model.changeRange(minOf(it, model.first), it) }
    }
    Row(horizontalArrangement = Arrangement.spacedBy(12.dp)) {
        OutlinedButton(model::readRange, Modifier.weight(1f)) { Text("Read these") }
        OutlinedButton({ model.changeRange(1, pages) }, Modifier.weight(1f)) { Text("All pages") }
    }

    Heading("Skip headers and footers")
    Hint("Drag the red handles on the page, or type how much of the page to leave out.")
    Row(horizontalArrangement = Arrangement.spacedBy(12.dp)) {
        NumberField("Top %", (model.options.top * 100).roundToInt(), Modifier.weight(1f)) {
            model.changeMargins(it.coerceIn(0, 45) / 100f, model.options.bottom)
        }
        NumberField("Bottom %", (model.options.bottom * 100).roundToInt(), Modifier.weight(1f)) {
            model.changeMargins(model.options.top, it.coerceIn(0, 45) / 100f)
        }
    }
    OutlinedButton(model::findMargins, Modifier.fillMaxWidth()) { Text("Find them for me") }

    Heading("Leave unread")
    for ((kind, label) in SKIPS) {
        Tick(label, kind in model.options.skip) { on ->
            val kinds = if (on) model.options.skip + kind else model.options.skip - kind
            model.changeSkip(kinds, model.options.citations)
        }
    }
    Tick("Citation numbers like [12]", model.options.citations) {
        model.changeSkip(model.options.skip, it)
    }

    Heading("Bookmarks")
    if (model.bookmarks.isEmpty()) Hint("None yet. The ribbon button marks the current word.")
    model.bookmarks.forEachIndexed { n, mark ->
        Row(
            Modifier.fillMaxWidth().clickableRow { model.openBookmark(mark) },
            verticalAlignment = Alignment.CenterVertically,
        ) {
            Column(Modifier.weight(1f).padding(vertical = 8.dp)) {
                Text("Page ${mark.page + 1}", style = MaterialTheme.typography.titleSmall)
                Text(mark.text, maxLines = 2, color = MaterialTheme.colorScheme.onSurfaceVariant)
            }
            IconButton({ model.removeBookmark(n) }) {
                Glyph(R.drawable.ic_close, "Remove bookmark on page ${mark.page + 1}")
            }
        }
    }
}

@Composable
private fun Heading(text: String) =
    Text(text, Modifier.padding(top = 12.dp), style = MaterialTheme.typography.titleMedium)

@Composable
private fun Hint(text: String) = Text(
    text, style = MaterialTheme.typography.bodyMedium, color = MaterialTheme.colorScheme.onSurfaceVariant,
)

@Composable
private fun Tick(label: String, on: Boolean, change: (Boolean) -> Unit) = Row(
    Modifier.fillMaxWidth().heightIn(min = 48.dp).toggleable(on, role = Role.Checkbox, onValueChange = change),
    Arrangement.spacedBy(12.dp), Alignment.CenterVertically,
) {
    Checkbox(on, null)
    Text(label)
}

/** Applies the number when the keyboard is closed or the field is left. */
@Composable
private fun NumberField(label: String, value: Int, modifier: Modifier, apply: (Int) -> Unit) {
    var text by remember(value) { mutableStateOf(value.toString()) }
    var focused by remember { mutableStateOf(false) }
    val focus = LocalFocusManager.current
    val finish = {
        val number = text.toIntOrNull()
        if (number != null && number != value) apply(number) else text = value.toString()
    }
    OutlinedTextField(
        text, { text = it.filter(Char::isDigit).take(6) },
        modifier.onFocusChanged {
            if (focused && !it.isFocused) finish()
            focused = it.isFocused
        },
        label = { Text(label) }, singleLine = true,
        keyboardOptions = KeyboardOptions(keyboardType = KeyboardType.Number, imeAction = ImeAction.Done),
        keyboardActions = KeyboardActions(onDone = { focus.clearFocus() }),
    )
}

@Composable
private fun VoiceDialog(model: ReaderModel, close: () -> Unit) {
    val context = LocalContext.current
    var all by remember { mutableStateOf<List<Voice>?>(null) }
    LaunchedEffect(Unit) { all = model.voices.list() }
    val languages = all.orEmpty().map { it.locale.language }.distinct()
        .sortedBy { Locale.forLanguageTag(it).displayLanguage }
    var language by remember(all) {
        val own = model.voice?.locale?.language ?: Locale.getDefault().language
        mutableStateOf(if (own in languages) own else languages.firstOrNull().orEmpty())
    }
    var picking by remember { mutableStateOf(false) }
    val shown = all.orEmpty().filter { it.locale.language == language }

    AlertDialog(
        close,
        title = { Text("Voice") },
        confirmButton = { TextButton(close) { Text("Done") } },
        dismissButton = {
            TextButton({
                runCatching {
                    context.startActivity(
                        Intent(TextToSpeech.Engine.ACTION_INSTALL_TTS_DATA).addFlags(Intent.FLAG_ACTIVITY_NEW_TASK),
                    )
                }.onFailure { model.message = "Open your phone's text-to-speech settings to add voices." }
            }) { Text("Get more voices") }
        },
        text = {
            Column(verticalArrangement = Arrangement.spacedBy(8.dp)) {
                if (all?.isEmpty() == true) {
                    Text("No voices were found. Press “Get more voices” to install some.")
                }
                if (languages.size > 1) {
                    OutlinedButton({ picking = true }) { Text(Locale.forLanguageTag(language).displayLanguage) }
                    DropdownMenu(picking, { picking = false }) {
                        for (code in languages) {
                            DropdownMenuItem({ Text(Locale.forLanguageTag(code).displayLanguage) }, {
                                language = code
                                picking = false
                            })
                        }
                    }
                }
                LazyColumn(Modifier.heightIn(max = 420.dp)) {
                    items(shown, { it.name }) { voice ->
                        val number = shown.filter { it.locale == voice.locale }.indexOf(voice) + 1
                        val place = voice.locale.displayCountry.ifEmpty { voice.locale.displayLanguage }
                        val ready = Voices.isInstalled(voice)
                        Row(
                            Modifier.fillMaxWidth().heightIn(min = 56.dp).clickableRow {
                                if (ready) {
                                    model.changeVoice(voice)
                                } else {
                                    model.message = "Download this voice first, with “Get more voices”."
                                }
                            },
                            verticalAlignment = Alignment.CenterVertically,
                        ) {
                            RadioButton(voice.name == model.voice?.name, null, Modifier.padding(end = 10.dp), ready)
                            Column(Modifier.weight(1f)) {
                                Text("$place, voice $number")
                                if (!ready) Hint("Not downloaded yet")
                            }
                            if (ready) TextButton({ model.tryVoice(voice) }) { Text("Listen") }
                        }
                    }
                }
            }
        },
    )
}
