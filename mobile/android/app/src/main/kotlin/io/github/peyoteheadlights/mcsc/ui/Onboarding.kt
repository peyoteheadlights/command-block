package io.github.peyoteheadlights.mcsc.ui

import androidx.activity.compose.BackHandler
import androidx.compose.foundation.Image
import androidx.compose.foundation.background
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.BoxWithConstraints
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.ColumnScope
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.heightIn
import androidx.compose.foundation.layout.imePadding
import androidx.compose.foundation.layout.offset
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.requiredSize
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.layout.widthIn
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.foundation.text.KeyboardActions
import androidx.compose.foundation.text.KeyboardOptions
import androidx.compose.foundation.verticalScroll
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.rounded.Check
import androidx.compose.material.icons.rounded.Close
import androidx.compose.material.icons.rounded.Computer
import androidx.compose.material.icons.rounded.Fingerprint
import androidx.compose.material.icons.rounded.Keyboard
import androidx.compose.material.icons.rounded.Link
import androidx.compose.material.icons.rounded.Lock
import androidx.compose.material3.Button
import androidx.compose.material3.CircularProgressIndicator
import androidx.compose.material3.ExperimentalMaterial3Api
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.OutlinedButton
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.Scaffold
import androidx.compose.material3.SheetValue
import androidx.compose.material3.TextButton
import androidx.compose.material3.rememberModalBottomSheetState
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.platform.LocalClipboardManager
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.res.painterResource
import androidx.compose.ui.semantics.heading
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.text.font.FontFamily
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.input.ImeAction
import androidx.compose.ui.text.input.KeyboardType
import androidx.compose.ui.text.input.PasswordVisualTransformation
import androidx.compose.ui.text.style.TextAlign
import androidx.compose.ui.unit.dp
import io.github.peyoteheadlights.mcsc.R
import io.github.peyoteheadlights.mcsc.core.Moderators
import io.github.peyoteheadlights.mcsc.core.formatFingerprint
/** The screens before the app is paired and signed in. On an upright
 * phone the short forms are bottom sheets over Welcome. */
@Composable
fun Onboarding(vm: AppViewModel) {
    if (compactPhone()) PhoneOnboarding(vm) else WideOnboarding(vm)
}

@Composable
private fun PhoneOnboarding(vm: AppViewModel) {
    when (val stage = vm.stage) {
        Stage.Welcome -> WelcomeHero(vm)
        is Stage.Type -> OverWelcome(vm, onDismiss = { vm.back() }) {
            SheetTitle(t("mobile.type.title"))
            AddressForm(vm, stage, phone = true)
        }
        Stage.Checking -> OverWelcome(vm, onDismiss = null) {
            Row(verticalAlignment = Alignment.CenterVertically, modifier = Modifier.padding(vertical = 16.dp)) {
                CircularProgressIndicator(Modifier.size(28.dp))
                Spacer(Modifier.width(16.dp))
                Text(t("mobile.pair.checking"), style = LocalType.current.body, color = LocalColors.current.text2)
            }
        }
        is Stage.Confirm -> OverWelcome(vm, onDismiss = { vm.back() }, back = true) {
            SheetTitle(t("mobile.pair.confirm_title"))
            FingerprintCheck(vm, stage, phone = true)
        }
        is Stage.Problem -> {
            BackHandler { vm.back() }
            CantReach(vm, stage)
        }
        is Stage.SignIn -> OverWelcome(vm, onDismiss = null) {
            SheetTitle(t("mobile.signin.title"), vm.pairing?.let { t("mobile.signin.pc", "host" to it.host) })
            SignInForm(vm, stage, phone = true)
        }
        is Stage.Invite -> OverWelcome(vm, onDismiss = { vm.back() }, back = true) {
            SheetTitle(t("mobile.invite.title"), vm.pairing?.let { t("mobile.signin.pc", "host" to it.host) })
            InviteForm(vm, stage, phone = true)
        }
        Stage.Scan, is Stage.Switch, Stage.Ready -> WideOnboarding(vm)
    }
}

/** Tablets and phones on their side: one page per step. */
@Composable
private fun WideOnboarding(vm: AppViewModel) {
    when (val stage = vm.stage) {
        Stage.Welcome -> Welcome(vm)
        Stage.Scan -> {
            BackHandler { vm.back() }
            ScanScreen(
                onCode = { vm.submit(it, scanned = true) },
                onType = { vm.go(Stage.Type()) },
                onBack = { vm.back() },
            )
        }
        is Stage.Type -> {
            BackHandler { vm.back() }
            TypeAddress(vm, stage)
        }
        Stage.Checking -> Busy(t("mobile.pair.checking"))
        is Stage.Confirm -> {
            BackHandler { vm.back() }
            ConfirmFingerprint(vm, stage)
        }
        is Stage.Problem -> {
            BackHandler { vm.back() }
            Problem(vm, stage)
        }
        is Stage.Switch -> {
            BackHandler { vm.back() }
            Page {}
            Confirm(
                title = t("mobile.rescan.other_title"),
                body = t(
                    "mobile.rescan.other_body",
                    "address" to "${stage.pairing.host}:${stage.pairing.port}",
                    "current" to "${stage.current.host}:${stage.current.port}",
                ),
                confirm = t("mobile.rescan.switch"),
                danger = true,
                onConfirm = { vm.check(stage.pairing) },
                onDismiss = { vm.back() },
            )
        }
        is Stage.SignIn -> SignIn(vm, stage)
        is Stage.Invite -> {
            BackHandler { vm.back() }
            InviteAccount(vm, stage)
        }
        Stage.Ready -> Unit
    }
}

@Composable
private fun Page(title: String? = null, onBack: (() -> Unit)? = null, content: @Composable () -> Unit) {
    val colors = LocalColors.current
    Scaffold(
        containerColor = colors.sheet,
        topBar = { if (title != null || onBack != null) Bar(title ?: "", onBack) },
    ) { padding ->
        Column(
            Modifier
                .padding(padding)
                .fillMaxSize()
                .imePadding()
                .verticalScroll(rememberScrollState())
                .padding(horizontal = 24.dp, vertical = 16.dp),
            verticalArrangement = Arrangement.spacedBy(14.dp),
        ) { content() }
    }
}

@Composable
private fun Lead(text: String) {
    Text(text, style = MaterialTheme.typography.bodyLarge, color = LocalColors.current.text2)
}

@Composable
private fun Welcome(vm: AppViewModel) {
    val context = LocalContext.current
    val clipboard = LocalClipboardManager.current
    Page {
        Spacer(Modifier.height(24.dp))
        Text(
            t("mobile.welcome.title"),
            style = MaterialTheme.typography.headlineMedium,
            color = LocalColors.current.text,
            modifier = Modifier.semantics { heading() },
        )
        Lead(t("mobile.welcome.lead"))
        Card(Modifier.padding(vertical = 8.dp)) {
            Text(
                t("mobile.welcome.need_tailscale"),
                color = LocalColors.current.text,
                modifier = Modifier.padding(16.dp),
            )
            Item(t("mobile.welcome.get_tailscale"), onClick = { openLink(context, Links.TAILSCALE_ANDROID) }, external = true)
        }
        Button(onClick = { vm.go(Stage.Scan) }, modifier = Modifier.fillMaxWidth().height(52.dp)) {
            Text(t("mobile.welcome.scan"))
        }
        Note(t("mobile.welcome.scan_hint"), modifier = Modifier.padding(horizontal = 0.dp))
        TextButton(onClick = { vm.go(Stage.Type()) }, modifier = Modifier.fillMaxWidth()) {
            Text(t("mobile.welcome.type"))
        }
        OutlinedButton(onClick = { vm.pasteInvite(clipboard.getText()?.text) }, modifier = Modifier.fillMaxWidth()) {
            Text(t("mobile.welcome.paste"))
        }
        Note(t("mobile.welcome.paste_hint"), modifier = Modifier.padding(horizontal = 0.dp))
    }
}

/** An invite opened: the name the owner chose is filled in; they choose the password. */
@Composable
private fun InviteAccount(vm: AppViewModel, stage: Stage.Invite) {
    Page(t("mobile.invite.title"), onBack = { vm.back() }) {
        Lead(t("mobile.invite.lead"))
        vm.pairing?.let { Note(t("mobile.signin.pc", "host" to it.host), modifier = Modifier.padding(horizontal = 0.dp)) }
        InviteForm(vm, stage, phone = false)
    }
}

/** The invite's fields; [phone] drops the explaining lines and uses the phone's buttons. */
@Composable
private fun InviteForm(vm: AppViewModel, stage: Stage.Invite, phone: Boolean) {
    var password by rememberSaveable { mutableStateOf("") }
    var repeat by rememberSaveable { mutableStateOf("") }
    val short = password.isNotEmpty() && password.length < Moderators.MIN_PASSWORD
    val mismatch = repeat.isNotEmpty() && password != repeat
    val ready = !stage.busy && password.length >= Moderators.MIN_PASSWORD && password == repeat
    Column(verticalArrangement = Arrangement.spacedBy(14.dp)) {
        stage.problem?.let { Text(it.text(), color = LocalColors.current.danger) }
        OutlinedTextField(
            value = stage.invite.username,
            onValueChange = {},
            readOnly = true,
            label = { Text(t("mobile.invite.name")) },
            singleLine = true,
            modifier = Modifier.fillMaxWidth(),
        )
        PasswordField(
            password,
            { password = it },
            t("mobile.invite.password"),
            error = if (short) t("mobile.invite.too_short") else null,
            hint = if (phone) null else t("mobile.invite.hint"),
        )
        PasswordField(repeat, { repeat = it }, t("mobile.invite.repeat"), error = if (mismatch) t("mobile.invite.mismatch") else null)
        val go = t(if (stage.busy) "mobile.invite.going" else "mobile.invite.go")
        if (phone) {
            CbButton(go, onClick = { if (ready) vm.acceptInvite(password) }, enabled = ready, big = true, modifier = Modifier.fillMaxWidth())
        } else {
            Button(
                onClick = { if (ready) vm.acceptInvite(password) },
                enabled = ready,
                modifier = Modifier.fillMaxWidth().height(52.dp),
            ) { Text(go) }
            Note(t("mobile.signin.stays"), modifier = Modifier.padding(horizontal = 0.dp))
        }
    }
}

@Composable
private fun TypeAddress(vm: AppViewModel, stage: Stage.Type) {
    Page(t("mobile.type.title"), onBack = { vm.back() }) { AddressForm(vm, stage, phone = false) }
}

@Composable
private fun AddressForm(vm: AppViewModel, stage: Stage.Type, phone: Boolean) {
    var text by rememberSaveable { mutableStateOf("") }
    // The phone shows only a problem under the field, no example line.
    val under = stage.problem?.text() ?: if (phone) null else t("mobile.type.hint")
    Column(verticalArrangement = Arrangement.spacedBy(14.dp)) {
        OutlinedTextField(
            value = text,
            onValueChange = { text = it },
            label = { Text(t("mobile.type.label")) },
            singleLine = true,
            isError = stage.problem != null,
            supportingText = under?.let { { Text(it) } },
            keyboardOptions = KeyboardOptions(keyboardType = KeyboardType.Uri, imeAction = ImeAction.Go, autoCorrectEnabled = false),
            keyboardActions = KeyboardActions(onGo = { vm.submit(text, scanned = false) }),
            modifier = Modifier.fillMaxWidth(),
        )
        if (phone) {
            CbButton(t("mobile.type.go"), onClick = { vm.submit(text, scanned = false) }, enabled = text.isNotBlank(), big = true, modifier = Modifier.fillMaxWidth())
        } else {
            Button(
                onClick = { vm.submit(text, scanned = false) },
                enabled = text.isNotBlank(),
                modifier = Modifier.fillMaxWidth().height(52.dp),
            ) { Text(t("mobile.type.go")) }
        }
    }
}

@Composable
fun Busy(text: String) {
    Column(
        Modifier.fillMaxSize(),
        verticalArrangement = Arrangement.Center,
        horizontalAlignment = Alignment.CenterHorizontally,
    ) {
        CircularProgressIndicator()
        Spacer(Modifier.height(16.dp))
        Text(text, color = LocalColors.current.text2)
    }
}

@Composable
private fun ConfirmFingerprint(vm: AppViewModel, stage: Stage.Confirm) {
    Page(t("mobile.pair.confirm_title"), onBack = { vm.back() }) {
        Lead(t("mobile.pair.confirm_lead"))
        FingerprintCheck(vm, stage, phone = false)
    }
}

@Composable
private fun FingerprintCheck(vm: AppViewModel, stage: Stage.Confirm, phone: Boolean) {
    var refused by rememberSaveable { mutableStateOf(false) }
    val colors = LocalColors.current
    Column(verticalArrangement = Arrangement.spacedBy(14.dp)) {
        if (phone) {
            // The PC, then its fingerprint in a sunken box, read as one each.
            Row(
                verticalAlignment = Alignment.CenterVertically,
                modifier = Modifier.semantics(mergeDescendants = true) {}.padding(vertical = 4.dp),
            ) {
                Icon(Icons.Rounded.Computer, contentDescription = null, tint = colors.text2)
                Spacer(Modifier.width(14.dp))
                Column {
                    Text(stage.pairing.host, style = LocalType.current.h2, color = colors.text)
                    Text("${stage.pairing.port}", style = LocalType.current.small, color = colors.text2)
                }
            }
            Column(Modifier.semantics(mergeDescendants = true) {}, verticalArrangement = Arrangement.spacedBy(4.dp)) {
                Text(t("pair.fingerprint"), style = LocalType.current.small, color = colors.text2)
                Text(
                    formatFingerprint(stage.fingerprint),
                    fontFamily = FontFamily.Monospace,
                    color = colors.text,
                    textAlign = TextAlign.Center,
                    modifier = Modifier
                        .fillMaxWidth()
                        .background(colors.sunken, RoundedCornerShape(12.dp))
                        .padding(14.dp),
                )
            }
        } else {
            Card {
                Item(t("pair.fingerprint"))
                Text(
                    formatFingerprint(stage.fingerprint),
                    fontFamily = FontFamily.Monospace,
                    color = colors.text,
                    modifier = Modifier.padding(start = 16.dp, end = 16.dp, bottom = 16.dp),
                )
            }
        }
        if (refused) {
            Text(t("mobile.pair.confirm_no_body"), color = colors.danger)
            if (phone) {
                CbButton(t("mobile.welcome.scan"), onClick = { vm.go(Stage.Scan) }, icon = CbIcons.qr, big = true, modifier = Modifier.fillMaxWidth())
            } else {
                Button(onClick = { vm.go(Stage.Scan) }, modifier = Modifier.fillMaxWidth()) { Text(t("mobile.welcome.scan")) }
            }
        } else if (phone) {
            CbButton(
                t("mobile.pair.confirm_yes"),
                onClick = { vm.confirmFingerprint(stage.pairing, stage.fingerprint) },
                icon = Icons.Rounded.Check,
                big = true,
                modifier = Modifier.fillMaxWidth(),
            )
            CbButton(
                t("mobile.pair.confirm_no"),
                onClick = { refused = true },
                kind = ButtonKind.DANGER,
                icon = Icons.Rounded.Close,
                big = true,
                modifier = Modifier.fillMaxWidth(),
            )
        } else {
            Button(
                onClick = { vm.confirmFingerprint(stage.pairing, stage.fingerprint) },
                modifier = Modifier.fillMaxWidth().height(52.dp),
            ) { Text(t("mobile.pair.confirm_yes")) }
            OutlinedButton(onClick = { refused = true }, modifier = Modifier.fillMaxWidth()) {
                Text(t("mobile.pair.confirm_no"))
            }
        }
    }
}

@Composable
private fun Problem(vm: AppViewModel, stage: Stage.Problem) {
    Page(onBack = { vm.back() }) {
        Text(stage.message.text(), style = MaterialTheme.typography.titleMedium, color = LocalColors.current.text)
        if (stage.message.key == "mobile.error.unreachable") Lead(t("mobile.help.unreachable_body"))
        if (stage.message.key == "mobile.error.certificate_changed") Lead(t("mobile.help.certificate_body"))
        val retry = stage.retry
        if (retry != null) {
            Button(onClick = { vm.check(retry) }, modifier = Modifier.fillMaxWidth()) { Text(t("mobile.pair.try_again")) }
        }
        Button(onClick = { vm.go(Stage.Scan) }, modifier = Modifier.fillMaxWidth().height(52.dp)) {
            Text(t("mobile.welcome.scan"))
        }
        TextButton(onClick = { vm.go(Stage.Type()) }, modifier = Modifier.fillMaxWidth()) { Text(t("mobile.welcome.type")) }
    }
}

@Composable
private fun SignIn(vm: AppViewModel, stage: Stage.SignIn) {
    Page(t("mobile.signin.title")) {
        Lead(t("mobile.signin.lead"))
        vm.pairing?.let { Note(t("mobile.signin.pc", "host" to it.host), modifier = Modifier.padding(horizontal = 0.dp)) }
        SignInForm(vm, stage, phone = false)
    }
}

@Composable
private fun SignInForm(vm: AppViewModel, stage: Stage.SignIn, phone: Boolean) {
    var username by rememberSaveable { mutableStateOf("") }
    var password by rememberSaveable { mutableStateOf("") }
    val submit = { if (username.isNotBlank() && password.isNotEmpty() && !stage.busy) vm.signIn(username, password) }
    val ready = !stage.busy && username.isNotBlank() && password.isNotEmpty()
    val go = t(if (stage.busy) "login.signing_in" else "login.sign_in")
    Column(verticalArrangement = Arrangement.spacedBy(14.dp)) {
        stage.problem?.let { Text(it.text(), color = LocalColors.current.danger) }
        OutlinedTextField(
            value = username,
            onValueChange = { username = it },
            label = { Text(t("login.username")) },
            singleLine = true,
            keyboardOptions = KeyboardOptions(autoCorrectEnabled = false, imeAction = ImeAction.Next),
            modifier = Modifier.fillMaxWidth(),
        )
        OutlinedTextField(
            value = password,
            onValueChange = { password = it },
            label = { Text(t("login.password")) },
            singleLine = true,
            visualTransformation = PasswordVisualTransformation(),
            keyboardOptions = KeyboardOptions(keyboardType = KeyboardType.Password, imeAction = ImeAction.Done),
            keyboardActions = KeyboardActions(onDone = { submit() }),
            modifier = Modifier.fillMaxWidth(),
        )
        if (phone) {
            CbButton(go, onClick = submit, enabled = ready, big = true, modifier = Modifier.fillMaxWidth())
            TextButton(onClick = { vm.forgetPc() }, modifier = Modifier.fillMaxWidth()) {
                Text(t("mobile.settings.forget_pc"), color = LocalColors.current.danger, fontWeight = FontWeight.Medium)
            }
        } else {
            Button(onClick = submit, enabled = ready, modifier = Modifier.fillMaxWidth().height(52.dp)) { Text(go) }
            Note(t("mobile.signin.stays"), modifier = Modifier.padding(horizontal = 0.dp))
            TextButton(onClick = { vm.forgetPc() }, modifier = Modifier.fillMaxWidth()) {
                Text(t("mobile.settings.forget_pc"))
            }
        }
    }
}

/** Shown over everything until the phone's own unlock succeeds. */
@Composable
fun LockScreen(available: Boolean, onUnlock: () -> Unit) {
    if (compactPhone()) {
        Hero(
            picture = { Logo() },
            title = t("mobile.lock.title"),
            under = {
                if (available) {
                    // The fingerprint floats under the title; the button keeps its lock.
                    Box(
                        Modifier.padding(top = 30.dp).size(64.dp).background(LocalColors.current.accentSoft, RoundedCornerShape(20.dp)),
                        contentAlignment = Alignment.Center,
                    ) { Icon(Icons.Rounded.Fingerprint, contentDescription = null, tint = LocalColors.current.accentInk, modifier = Modifier.size(34.dp)) }
                } else {
                    Text(t("mobile.lock.unavailable"), style = LocalType.current.body, color = LocalColors.current.text2, textAlign = TextAlign.Center)
                }
            },
        ) {
            CbButton(t("mobile.lock.unlock"), onClick = onUnlock, icon = Icons.Rounded.Lock, big = true, modifier = Modifier.fillMaxWidth())
        }
        return
    }
    Page {
        Spacer(Modifier.height(48.dp))
        Text(
            t("mobile.lock.title"),
            style = MaterialTheme.typography.headlineSmall,
            color = LocalColors.current.text,
            modifier = Modifier.semantics { heading() },
        )
        if (!available) Lead(t("mobile.lock.unavailable"))
        Button(onClick = onUnlock, modifier = Modifier.fillMaxWidth().height(52.dp)) { Text(t("mobile.lock.unlock")) }
    }
}

/** Welcome, Can't reach and Unlock: the picture, the big title under it,
 * and the buttons at the bottom, in the same spots on all three. */
@Composable
private fun Hero(
    picture: @Composable () -> Unit,
    title: String,
    under: @Composable ColumnScope.() -> Unit = {},
    buttons: @Composable ColumnScope.() -> Unit,
) {
    Scaffold(containerColor = LocalColors.current.sheet) { padding ->
        BoxWithConstraints(Modifier.padding(padding).fillMaxSize()) {
            Column(
                Modifier
                    .verticalScroll(rememberScrollState())
                    .heightIn(min = maxHeight)
                    .padding(horizontal = 20.dp),
                verticalArrangement = Arrangement.SpaceBetween,
            ) {
                Column(
                    Modifier.fillMaxWidth().padding(top = 70.dp),
                    horizontalAlignment = Alignment.CenterHorizontally,
                    verticalArrangement = Arrangement.spacedBy(12.dp),
                ) {
                    picture()
                    Text(
                        title,
                        style = LocalType.current.h1,
                        color = LocalColors.current.text,
                        textAlign = TextAlign.Center,
                        modifier = Modifier.widthIn(max = 300.dp).semantics { heading() },
                    )
                    under()
                }
                Column(
                    Modifier.fillMaxWidth().padding(top = 24.dp, bottom = 20.dp),
                    verticalArrangement = Arrangement.spacedBy(10.dp),
                ) { buttons() }
            }
        }
    }
}

/** The app's own icon, cut to the part a launcher shows. */
@Composable
private fun Logo() {
    Box(Modifier.size(112.dp).clip(RoundedCornerShape(28.dp)), contentAlignment = Alignment.Center) {
        // The icon's foreground is drawn for a 108 grid with 72 showing.
        Image(painterResource(R.drawable.ic_launcher_logo), contentDescription = null, modifier = Modifier.requiredSize(168.dp))
    }
}

@Composable
private fun WelcomeHero(vm: AppViewModel) {
    val clipboard = LocalClipboardManager.current
    Hero(picture = { Logo() }, title = t("mobile.welcome.title")) {
        CbButton(t("mobile.welcome.scan"), onClick = { vm.go(Stage.Scan) }, icon = CbIcons.qr, big = true, modifier = Modifier.fillMaxWidth())
        CbButton(
            t("mobile.welcome.type"),
            onClick = { vm.go(Stage.Type()) },
            kind = ButtonKind.PLAIN,
            icon = Icons.Rounded.Keyboard,
            big = true,
            modifier = Modifier.fillMaxWidth(),
        )
        TextButton(
            onClick = { vm.pasteInvite(clipboard.getText()?.text) },
            modifier = Modifier.fillMaxWidth().heightIn(min = 52.dp),
        ) {
            Icon(Icons.Rounded.Link, contentDescription = null, tint = LocalColors.current.accentInk, modifier = Modifier.size(20.dp))
            Spacer(Modifier.width(8.dp))
            Text(t("mobile.welcome.paste"), style = LocalType.current.button, color = LocalColors.current.accentInk)
        }
    }
}

/** Welcome, dimmed under a bottom sheet sized to [content]. A null
 * [onDismiss] keeps the sheet up until the step itself moves on. */
@OptIn(ExperimentalMaterial3Api::class)
@Composable
private fun OverWelcome(
    vm: AppViewModel,
    onDismiss: (() -> Unit)?,
    back: Boolean = false,
    content: @Composable ColumnScope.() -> Unit,
) {
    WelcomeHero(vm)
    val state = rememberModalBottomSheetState(
        skipPartiallyExpanded = true,
        confirmValueChange = { it != SheetValue.Hidden || onDismiss != null },
    )
    CbBottomSheet(onDismiss = { onDismiss?.invoke() }, state = state) {
        Column(
            Modifier
                .fillMaxWidth()
                .imePadding()
                .verticalScroll(rememberScrollState())
                .padding(start = 18.dp, end = 18.dp, bottom = 40.dp),
            verticalArrangement = Arrangement.spacedBy(12.dp),
        ) {
            if (back && onDismiss != null) {
                IconButton(onClick = onDismiss, modifier = Modifier.offset(x = (-12).dp)) {
                    Icon(CbIcons.back, contentDescription = t("mobile.common.close"))
                }
            }
            content()
        }
    }
}

@Composable
private fun SheetTitle(title: String, sub: String? = null) {
    Column {
        Text(title, style = LocalType.current.h1, color = LocalColors.current.text, modifier = Modifier.semantics { heading() })
        if (sub != null) Text(sub, style = LocalType.current.small, color = LocalColors.current.text2, modifier = Modifier.padding(top = 2.dp))
    }
}

/** A problem reaching or trusting the PC, with the PC it was about. */
@Composable
private fun CantReach(vm: AppViewModel, stage: Stage.Problem) {
    val colors = LocalColors.current
    val retry = stage.retry
    Hero(
        picture = {
            Box(
                Modifier.size(112.dp).background(colors.dangerSoft, RoundedCornerShape(32.dp)),
                contentAlignment = Alignment.Center,
            ) { Icon(Icons.Rounded.Computer, contentDescription = null, tint = colors.danger, modifier = Modifier.size(56.dp)) }
        },
        title = stage.message.text(),
        under = { if (retry != null) Text(retry.host, style = LocalType.current.small, color = colors.text2) },
    ) {
        if (retry != null) {
            CbButton(t("mobile.pair.try_again"), onClick = { vm.check(retry) }, icon = CbIcons.restart, big = true, modifier = Modifier.fillMaxWidth())
        }
        CbButton(t("mobile.pair.start_over"), onClick = { vm.back() }, kind = ButtonKind.PLAIN, big = true, modifier = Modifier.fillMaxWidth())
    }
}
