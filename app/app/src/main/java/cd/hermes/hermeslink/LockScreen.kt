package cd.hermes.hermeslink

import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.text.KeyboardActions
import androidx.compose.foundation.text.KeyboardOptions
import androidx.compose.material3.Button
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.res.stringResource
import androidx.compose.ui.text.input.ImeAction
import androidx.compose.ui.text.input.KeyboardType
import androidx.compose.ui.text.input.PasswordVisualTransformation
import androidx.compose.ui.text.style.TextAlign
import cd.hermes.hermeslink.ui.Ux
import androidx.compose.ui.unit.dp

private const val PIN_MIN_LENGTH = 4

/** Full-screen gate shown when a PIN is configured and the app is locked. */
@Composable
fun LockScreen(
    title: String,
    onSubmit: (String) -> Result<Unit>,
    /** Digits of the stored PIN, so the last keystroke can unlock without a button press. */
    expectedLength: Int? = null,
) {
    val ctx = androidx.compose.ui.platform.LocalContext.current
    var pin by remember { mutableStateOf("") }
    var error by remember { mutableStateOf<String?>(null) }
    var submitting by remember { mutableStateOf(false) }

    fun tryUnlock() {
        if (submitting || pin.length < PIN_MIN_LENGTH) return
        submitting = true
        onSubmit(pin).fold(
            onSuccess = { pin = "" },
            // P1-7: never surface `locked:300` / `wrong pin (2 left)` verbatim.
            onFailure = { e ->
                error = Failures.text(ctx, e.message ?: "wrong pin")
                pin = ""
            },
        )
        submitting = false
    }

    Column(
        Modifier.fillMaxSize().padding(Ux.spaceXl),
        verticalArrangement = Arrangement.Center,
        horizontalAlignment = Alignment.CenterHorizontally,
    ) {
        Text(title, style = MaterialTheme.typography.headlineSmall)
        Spacer(Modifier.height(Ux.spaceLg))
        OutlinedTextField(
            value = pin,
            onValueChange = { value ->
                if (value.length <= 8 && value.all { it.isDigit() }) {
                    pin = value
                    error = null
                    // Auto-unlock on the last digit (owner, 2026-10-25). The length is stored with
                    // the PIN, so this never guesses: a 6-digit PIN unlocks at 6, not at 4.
                    if (expectedLength != null && value.length == expectedLength) tryUnlock()
                }
            },
            label = { Text(stringResource(R.string.pin_label)) },
            singleLine = true,
            visualTransformation = PasswordVisualTransformation(),
            keyboardOptions = KeyboardOptions(
                keyboardType = KeyboardType.NumberPassword, imeAction = ImeAction.Done
            ),
            keyboardActions = KeyboardActions(onDone = { tryUnlock() }),
            modifier = Modifier.fillMaxWidth(),
        )
        Spacer(Modifier.height(Ux.spaceSm))
        error?.let {
            Text(
                it,
                color = MaterialTheme.colorScheme.error,
                style = MaterialTheme.typography.bodySmall,
                textAlign = TextAlign.Center,
            )
            Spacer(Modifier.height(Ux.spaceSm))
        }
        // Kept as a fallback (a PIN longer than expectedLength, or an auto-submit that failed
        // before the field cleared); the common path never needs this button.
        Button(
            enabled = pin.length >= PIN_MIN_LENGTH && !submitting,
            onClick = { tryUnlock() },
            modifier = Modifier.fillMaxWidth(),
        ) { Text(stringResource(R.string.pin_unlock)) }
        Spacer(Modifier.height(Ux.spaceXs))
        Text(
            stringResource(R.string.pin_no_recovery),
            style = MaterialTheme.typography.bodySmall,
            color = MaterialTheme.colorScheme.onSurface.copy(alpha = 0.6f),
            textAlign = TextAlign.Center,
        )
    }
}

/** Two-step PIN setup: enter, then confirm. */
@Composable
fun SetPinScreen(onCancel: () -> Unit, onDone: (String) -> Unit) {
    var first by remember { mutableStateOf("") }
    var second by remember { mutableStateOf("") }
    var error by remember { mutableStateOf<String?>(null) }

    Column(
        Modifier.fillMaxSize().padding(Ux.spaceXl),
        verticalArrangement = Arrangement.Center,
    ) {
        Text(stringResource(R.string.pin_set_title), style = MaterialTheme.typography.headlineSmall)
        Spacer(Modifier.height(Ux.spaceMd))
        OutlinedTextField(
            value = first,
            onValueChange = { v -> if (v.length <= 8 && v.all { it.isDigit() }) { first = v; error = null } },
            label = { Text(stringResource(R.string.pin_enter)) },
            singleLine = true,
            visualTransformation = PasswordVisualTransformation(),
            keyboardOptions = KeyboardOptions(
                keyboardType = KeyboardType.NumberPassword, imeAction = ImeAction.Next
            ),
            modifier = Modifier.fillMaxWidth(),
        )
        Spacer(Modifier.height(Ux.spaceSm))
        OutlinedTextField(
            value = second,
            onValueChange = { v -> if (v.length <= 8 && v.all { it.isDigit() }) { second = v; error = null } },
            label = { Text(stringResource(R.string.pin_confirm)) },
            singleLine = true,
            visualTransformation = PasswordVisualTransformation(),
            keyboardOptions = KeyboardOptions(
                keyboardType = KeyboardType.NumberPassword, imeAction = ImeAction.Done
            ),
            modifier = Modifier.fillMaxWidth(),
        )
        Spacer(Modifier.height(Ux.spaceSm))
        error?.let {
            Text(it, color = MaterialTheme.colorScheme.error, style = MaterialTheme.typography.bodySmall)
            Spacer(Modifier.height(Ux.spaceSm))
        }
        Button(
            enabled = first.length >= PIN_MIN_LENGTH && second.length >= PIN_MIN_LENGTH,
            onClick = {
                when {
                    first.length < PIN_MIN_LENGTH ->
                        error = "PIN must be at least $PIN_MIN_LENGTH digits"
                    first != second -> error = "PINs do not match"
                    else -> onDone(first)
                }
            },
            modifier = Modifier.fillMaxWidth(),
        ) { Text(stringResource(R.string.pin_save)) }
        Spacer(Modifier.height(Ux.spaceXs))
        TextButton(onClick = onCancel, modifier = Modifier.fillMaxWidth()) {
            Text(stringResource(R.string.pin_cancel))
        }
    }
}
