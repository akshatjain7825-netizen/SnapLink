package com.snaplink.companion.ui.screens

import android.content.Intent
import android.net.Uri
import android.util.Size
import androidx.activity.compose.BackHandler
import androidx.camera.core.CameraSelector
import androidx.camera.core.ImageAnalysis
import androidx.camera.core.Preview
import androidx.camera.lifecycle.ProcessCameraProvider
import androidx.camera.view.PreviewView
import androidx.compose.foundation.background
import androidx.compose.foundation.border
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.statusBarsPadding
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.rounded.Close
import androidx.compose.material.icons.rounded.ContentCopy
import androidx.compose.material.icons.rounded.OpenInBrowser
import androidx.compose.material.icons.rounded.Send
import androidx.compose.material3.AlertDialog
import androidx.compose.material3.Button
import androidx.compose.material3.CircularProgressIndicator
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.OutlinedButton
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.Surface
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.DisposableEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.unit.dp
import androidx.compose.ui.viewinterop.AndroidView
import androidx.core.content.ContextCompat
import androidx.lifecycle.compose.LocalLifecycleOwner
import com.google.mlkit.vision.barcode.BarcodeScanning
import com.google.mlkit.vision.common.InputImage
import com.snaplink.companion.core.DeviceNamePolicy
import com.snaplink.companion.core.QrPairingPayload
import com.snaplink.companion.ui.theme.SnapAccent
import java.util.concurrent.Executors
import java.util.concurrent.atomic.AtomicBoolean

@Composable
fun QrScannerScreen(
    pairingOnly: Boolean,
    isPairing: Boolean,
    pairingError: String?,
    onPairingQrScanned: (String, String) -> Unit,
    onCopyCode: (String) -> Unit,
    onSendCodeToLaptop: (String) -> Unit,
    onClose: () -> Unit,
) {
    val context = LocalContext.current
    val lifecycleOwner = LocalLifecycleOwner.current
    val handled = remember { AtomicBoolean(false) }
    val scanner = remember { BarcodeScanning.getClient() }
    val executor = remember { Executors.newSingleThreadExecutor() }

    var pendingPairingQr by remember { mutableStateOf<Pair<String, QrPairingPayload>?>(null) }
    var deviceNameDraft by remember { mutableStateOf(DeviceNamePolicy.DEFAULT_NAME) }
    var scannedGeneral by remember { mutableStateOf<String?>(null) }
    var confirmUrl by remember { mutableStateOf<String?>(null) }

    BackHandler {
        when {
            confirmUrl != null -> confirmUrl = null
            pendingPairingQr != null -> {
                pendingPairingQr = null
                handled.set(false)
            }
            scannedGeneral != null -> {
                scannedGeneral = null
                handled.set(false)
            }
            else -> onClose()
        }
    }

    DisposableEffect(Unit) {
        onDispose {
            executor.shutdown()
            scanner.close()
        }
    }

    Box(modifier = Modifier.fillMaxSize().background(Color.Black)) {
        AndroidView(
            modifier = Modifier.fillMaxSize(),
            factory = { ctx ->
                val previewView = PreviewView(ctx)
                val future = ProcessCameraProvider.getInstance(ctx)
                future.addListener(
                    {
                        val provider = future.get()
                        val preview = Preview.Builder().build().also {
                            it.setSurfaceProvider(previewView.surfaceProvider)
                        }
                        @Suppress("DEPRECATION")
                        val analysis = ImageAnalysis.Builder()
                            .setTargetResolution(Size(1280, 720))
                            .setBackpressureStrategy(ImageAnalysis.STRATEGY_KEEP_ONLY_LATEST)
                            .build()
                        analysis.setAnalyzer(executor) { proxy ->
                            val media = proxy.image
                            if (media != null && !handled.get() && !isPairing) {
                                val img = InputImage.fromMediaImage(media, proxy.imageInfo.rotationDegrees)
                                scanner.process(img)
                                    .addOnSuccessListener { codes ->
                                        val raw = codes.firstOrNull { !it.rawValue.isNullOrBlank() }?.rawValue
                                        if (raw != null && handled.compareAndSet(false, true)) {
                                            val pairPayload = QrPairingPayload.parse(raw)
                                            if (pairPayload != null) {
                                                deviceNameDraft = DeviceNamePolicy.DEFAULT_NAME
                                                pendingPairingQr = raw to pairPayload
                                            } else if (pairingOnly) {
                                                onPairingQrScanned(raw, DeviceNamePolicy.DEFAULT_NAME)
                                            } else {
                                                scannedGeneral = raw
                                            }
                                        }
                                    }
                                    .addOnCompleteListener { proxy.close() }
                            } else {
                                proxy.close()
                            }
                        }
                        provider.unbindAll()
                        provider.bindToLifecycle(lifecycleOwner, CameraSelector.DEFAULT_BACK_CAMERA, preview, analysis)
                    },
                    ContextCompat.getMainExecutor(ctx),
                )
                previewView
            },
        )

        // Viewfinder reticle
        Box(
            modifier = Modifier
                .size(250.dp)
                .align(Alignment.Center)
                .border(2.5.dp, SnapAccent, RoundedCornerShape(20.dp)),
        )

        // Top bar
        Row(
            modifier = Modifier
                .fillMaxWidth()
                .statusBarsPadding()
                .padding(horizontal = 12.dp, vertical = 10.dp),
            verticalAlignment = Alignment.CenterVertically,
            horizontalArrangement = Arrangement.SpaceBetween,
        ) {
            Text(
                if (pairingOnly) "Scan SnapLink QR" else "QR & Barcode Scanner",
                style = MaterialTheme.typography.titleMedium,
                color = Color.White,
            )
            IconButton(onClick = onClose) {
                Icon(Icons.Rounded.Close, contentDescription = "Close", tint = Color.White)
            }
        }

        // Bottom hint / status card
        Surface(
            modifier = Modifier
                .align(Alignment.BottomCenter)
                .fillMaxWidth()
                .padding(20.dp),
            shape = RoundedCornerShape(16.dp),
            color = Color(0xCC12141A),
        ) {
            Column(
                modifier = Modifier.padding(16.dp),
                horizontalAlignment = Alignment.CenterHorizontally,
            ) {
                if (isPairing) {
                    CircularProgressIndicator(color = SnapAccent, modifier = Modifier.size(28.dp))
                    Spacer(Modifier.height(8.dp))
                    Text("Approve pairing request on your laptop...", color = Color.White)
                } else if (!pairingError.isNullOrBlank()) {
                    Text(pairingError, color = Color(0xFFFCA5A5), style = MaterialTheme.typography.bodySmall)
                    Spacer(Modifier.height(8.dp))
                    OutlinedButton(onClick = { handled.set(false) }) { Text("Scan Again") }
                } else {
                    Text(
                        if (pairingOnly) "Point your camera at the QR code on SnapLink Windows"
                        else "Point at a SnapLink pairing QR or any QR / barcode",
                        color = Color.White,
                        style = MaterialTheme.typography.bodySmall,
                    )
                }
            }
        }
    }

    pendingPairingQr?.let { (rawQr, payload) ->
        AlertDialog(
            onDismissRequest = {
                pendingPairingQr = null
                handled.set(false)
            },
            title = { Text("Name This Device") },
            text = {
                Column(verticalArrangement = Arrangement.spacedBy(10.dp)) {
                    Text(
                        "Pairing with ${payload.serverName}. Choose the friendly name shown on your laptop:",
                        style = MaterialTheme.typography.bodySmall,
                    )
                    OutlinedTextField(
                        value = deviceNameDraft,
                        onValueChange = { if (it.length <= DeviceNamePolicy.MAX_LENGTH) deviceNameDraft = it },
                        label = { Text("Device name") },
                        singleLine = true,
                        modifier = Modifier.fillMaxWidth(),
                    )
                }
            },
            confirmButton = {
                Button(
                    enabled = !isPairing,
                    onClick = {
                        val chosen = DeviceNamePolicy.normalize(deviceNameDraft)
                        pendingPairingQr = null
                        onPairingQrScanned(rawQr, chosen)
                    },
                ) { Text("Continue") }
            },
            dismissButton = {
                TextButton(
                    enabled = !isPairing,
                    onClick = {
                        pendingPairingQr = null
                        handled.set(false)
                    },
                ) { Text("Cancel") }
            },
        )
    }

    scannedGeneral?.let { code ->
        val isUrl = code.startsWith("http://", ignoreCase = true) || code.startsWith("https://", ignoreCase = true)
        AlertDialog(
            onDismissRequest = {
                scannedGeneral = null
                handled.set(false)
            },
            title = { Text("Code Detected") },
            text = { Text(code) },
            confirmButton = {
                Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                    TextButton(onClick = { onCopyCode(code) }) {
                        Icon(Icons.Rounded.ContentCopy, contentDescription = null, modifier = Modifier.size(16.dp))
                        Text(" Copy")
                    }
                    TextButton(onClick = {
                        onSendCodeToLaptop(code)
                        scannedGeneral = null
                        onClose()
                    }) {
                        Icon(Icons.Rounded.Send, contentDescription = null, modifier = Modifier.size(16.dp))
                        Text(" Send")
                    }
                    if (isUrl) {
                        Button(onClick = { confirmUrl = code }) {
                            Icon(Icons.Rounded.OpenInBrowser, contentDescription = null, modifier = Modifier.size(16.dp))
                            Text(" Open")
                        }
                    }
                }
            },
            dismissButton = {
                TextButton(onClick = {
                    scannedGeneral = null
                    handled.set(false)
                }) { Text("Again") }
            },
        )
    }

    confirmUrl?.let { url ->
        AlertDialog(
            onDismissRequest = { confirmUrl = null },
            title = { Text("Open external link?") },
            text = { Text("Are you sure you want to open:\n$url") },
            confirmButton = {
                Button(onClick = {
                    runCatching { context.startActivity(Intent(Intent.ACTION_VIEW, Uri.parse(url))) }
                    confirmUrl = null
                    scannedGeneral = null
                    onClose()
                }) { Text("Open") }
            },
            dismissButton = { TextButton(onClick = { confirmUrl = null }) { Text("Cancel") } },
        )
    }
}
