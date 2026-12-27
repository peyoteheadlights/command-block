package io.github.peyoteheadlights.mcsc.ui

import android.Manifest
import android.content.Intent
import android.content.pm.PackageManager
import android.net.Uri
import android.provider.Settings
import androidx.activity.compose.rememberLauncherForActivityResult
import androidx.activity.result.contract.ActivityResultContracts
import androidx.annotation.OptIn
import androidx.camera.core.CameraSelector
import androidx.camera.core.ExperimentalGetImage
import androidx.camera.core.ImageAnalysis
import androidx.camera.core.ImageProxy
import androidx.camera.core.Preview
import androidx.camera.lifecycle.ProcessCameraProvider
import androidx.camera.view.PreviewView
import androidx.compose.foundation.background
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.heightIn
import androidx.compose.foundation.layout.navigationBarsPadding
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.rounded.Keyboard
import androidx.compose.material3.Button
import androidx.compose.material3.ButtonDefaults
import androidx.compose.material3.ExperimentalMaterial3Api
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.material3.Scaffold
import androidx.compose.material3.TextButton
import androidx.compose.material3.TopAppBar
import androidx.compose.material3.TopAppBarDefaults
import androidx.compose.runtime.Composable
import androidx.compose.runtime.DisposableEffect
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberUpdatedState
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.drawBehind
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.Path
import androidx.compose.ui.graphics.StrokeCap
import androidx.compose.ui.graphics.drawscope.Stroke
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.semantics.heading
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.text.style.TextAlign
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import androidx.compose.ui.viewinterop.AndroidView
import androidx.core.content.ContextCompat
import androidx.lifecycle.compose.LocalLifecycleOwner
import com.google.mlkit.vision.barcode.BarcodeScannerOptions
import com.google.mlkit.vision.barcode.BarcodeScanning
import com.google.mlkit.vision.barcode.common.Barcode
import com.google.mlkit.vision.common.InputImage
import java.util.concurrent.Executors
import java.util.concurrent.atomic.AtomicBoolean

/**
 * The pairing code, read by the app's own camera view (CameraX, with the
 * barcode model inside the app, so nothing is sent anywhere). The camera
 * permission is asked here, the first time it is needed.
 */
@Composable
fun ScanScreen(onCode: (String) -> Unit, onType: () -> Unit, onBack: () -> Unit) {
    val context = LocalContext.current
    val hasCamera = remember { context.packageManager.hasSystemFeature(PackageManager.FEATURE_CAMERA_ANY) }
    var allowed by remember {
        mutableStateOf(ContextCompat.checkSelfPermission(context, Manifest.permission.CAMERA) == PackageManager.PERMISSION_GRANTED)
    }
    var asked by remember { mutableStateOf(false) }
    val ask = rememberLauncherForActivityResult(ActivityResultContracts.RequestPermission()) {
        allowed = it
        asked = true
    }
    LaunchedEffect(hasCamera) {
        if (hasCamera && !allowed) ask.launch(Manifest.permission.CAMERA)
    }
    val openSettings = {
        context.startActivity(Intent(Settings.ACTION_APPLICATION_DETAILS_SETTINGS, Uri.fromParts("package", context.packageName, null)))
    }
    if (compactPhone()) {
        DarkScan(hasCamera, allowed, asked, onCode, onType, onBack, openSettings)
        return
    }
    Scaffold(containerColor = LocalColors.current.sheet, topBar = { Bar(t("mobile.scan.title"), onBack) }) { padding ->
        Column(Modifier.padding(padding).fillMaxSize()) {
            when {
                !hasCamera -> Note(t("mobile.scan.no_camera"))
                allowed -> {
                    Box(Modifier.weight(1f).fillMaxWidth()) {
                        CameraPreview(onCode)
                    }
                    Note(t("mobile.scan.hint"))
                }
                asked -> {
                    Note(t("mobile.scan.camera_denied"))
                    Button(
                        onClick = openSettings,
                        modifier = Modifier.padding(horizontal = 20.dp),
                    ) { Text(t("mobile.scan.open_settings")) }
                }
            }
            TextButton(
                onClick = onType,
                modifier = Modifier.fillMaxWidth().padding(16.dp).align(Alignment.CenterHorizontally),
            ) { Text(t("mobile.welcome.type")) }
        }
    }
}

/** The upright phone's scan: the camera fills the screen, back sits where
 * every other page has it, and typing the address waits at the bottom. */
@kotlin.OptIn(ExperimentalMaterial3Api::class)
@Composable
private fun DarkScan(
    hasCamera: Boolean,
    allowed: Boolean,
    asked: Boolean,
    onCode: (String) -> Unit,
    onType: () -> Unit,
    onBack: () -> Unit,
    openSettings: () -> Unit,
) {
    Box(Modifier.fillMaxSize().background(Color.Black)) {
        when {
            !hasCamera -> Note(t("mobile.scan.no_camera"), color = Color.White, modifier = Modifier.align(Alignment.Center))
            allowed -> {
                CameraPreview(onCode)
                Viewfinder(Modifier.align(Alignment.Center))
            }
            asked -> Column(
                Modifier.align(Alignment.Center).padding(horizontal = 24.dp),
                horizontalAlignment = Alignment.CenterHorizontally,
                verticalArrangement = Arrangement.spacedBy(14.dp),
            ) {
                Text(t("mobile.scan.camera_denied"), color = Color.White, textAlign = TextAlign.Center)
                CbButton(t("mobile.scan.open_settings"), onClick = openSettings)
            }
        }
        Column(Modifier.fillMaxSize().navigationBarsPadding()) {
            TopAppBar(
                title = {},
                navigationIcon = {
                    IconButton(onClick = onBack) { Icon(CbIcons.back, contentDescription = t("mobile.common.close")) }
                },
                colors = TopAppBarDefaults.topAppBarColors(containerColor = Color.Transparent, navigationIconContentColor = Color.White),
            )
            Text(
                t("mobile.scan.title"),
                style = LocalType.current.h1.copy(fontSize = 22.sp, lineHeight = 28.sp),
                color = Color.White,
                textAlign = TextAlign.Center,
                modifier = Modifier.fillMaxWidth().semantics { heading() },
            )
            Spacer(Modifier.weight(1f))
            Button(
                onClick = onType,
                shape = RoundedCornerShape(14.dp),
                colors = ButtonDefaults.buttonColors(containerColor = Color.White.copy(alpha = 0.18f), contentColor = Color.White),
                modifier = Modifier.fillMaxWidth().padding(horizontal = 20.dp, vertical = 20.dp).heightIn(min = 52.dp),
            ) {
                Icon(Icons.Rounded.Keyboard, contentDescription = null, modifier = Modifier.size(20.dp))
                Spacer(Modifier.width(8.dp))
                Text(t("mobile.welcome.type"), style = LocalType.current.button)
            }
        }
    }
}

/** Four white corners that show where to hold the code. */
@Composable
private fun Viewfinder(modifier: Modifier) {
    Box(
        modifier.size(240.dp).drawBehind {
            val arm = 36.dp.toPx()
            val stroke = Stroke(width = 4.dp.toPx(), cap = StrokeCap.Round)
            val w = size.width
            val h = size.height
            val corners = listOf(
                Path().apply { moveTo(0f, arm); lineTo(0f, 0f); lineTo(arm, 0f) },
                Path().apply { moveTo(w - arm, 0f); lineTo(w, 0f); lineTo(w, arm) },
                Path().apply { moveTo(w, h - arm); lineTo(w, h); lineTo(w - arm, h) },
                Path().apply { moveTo(arm, h); lineTo(0f, h); lineTo(0f, h - arm) },
            )
            corners.forEach { drawPath(it, Color.White, style = stroke) }
        },
    )
}

@Composable
private fun CameraPreview(onCode: (String) -> Unit) {
    val context = LocalContext.current
    val owner = LocalLifecycleOwner.current
    val latest by rememberUpdatedState(onCode)
    val done = remember { AtomicBoolean(false) }
    val executor = remember { Executors.newSingleThreadExecutor() }
    val scanner = remember {
        BarcodeScanning.getClient(BarcodeScannerOptions.Builder().setBarcodeFormats(Barcode.FORMAT_QR_CODE).build())
    }
    val providerFuture = remember { ProcessCameraProvider.getInstance(context) }
    DisposableEffect(Unit) {
        onDispose {
            if (providerFuture.isDone) providerFuture.get().unbindAll()
            scanner.close()
            executor.shutdown()
        }
    }
    AndroidView(
        modifier = Modifier.fillMaxSize(),
        factory = { ctx ->
            val view = PreviewView(ctx)
            providerFuture.addListener({
                val provider = providerFuture.get()
                val preview = Preview.Builder().build()
                preview.setSurfaceProvider(view.surfaceProvider)
                val analysis = ImageAnalysis.Builder()
                    .setBackpressureStrategy(ImageAnalysis.STRATEGY_KEEP_ONLY_LATEST)
                    .build()
                analysis.setAnalyzer(executor) { image ->
                    read(scanner, image) { text ->
                        if (done.compareAndSet(false, true)) {
                            ContextCompat.getMainExecutor(ctx).execute { latest(text) }
                        }
                    }
                }
                provider.unbindAll()
                provider.bindToLifecycle(owner, CameraSelector.DEFAULT_BACK_CAMERA, preview, analysis)
            }, ContextCompat.getMainExecutor(ctx))
            view
        },
    )
}

@OptIn(ExperimentalGetImage::class)
private fun read(scanner: com.google.mlkit.vision.barcode.BarcodeScanner, image: ImageProxy, found: (String) -> Unit) {
    val media = image.image
    if (media == null) {
        image.close()
        return
    }
    scanner.process(InputImage.fromMediaImage(media, image.imageInfo.rotationDegrees))
        .addOnSuccessListener { codes -> codes.firstNotNullOfOrNull { it.rawValue }?.let(found) }
        .addOnCompleteListener { image.close() }
}
