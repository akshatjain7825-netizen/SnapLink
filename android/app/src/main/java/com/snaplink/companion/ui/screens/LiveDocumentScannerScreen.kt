package com.snaplink.companion.ui.screens

import android.graphics.Bitmap
import android.net.Uri
import android.view.Surface
import androidx.activity.compose.BackHandler
import androidx.camera.core.Camera
import androidx.camera.core.CameraSelector
import androidx.camera.core.FocusMeteringAction
import androidx.camera.core.ImageCapture
import androidx.camera.core.ImageCaptureException
import androidx.camera.core.Preview
import androidx.camera.lifecycle.ProcessCameraProvider
import androidx.camera.view.PreviewView
import androidx.compose.foundation.Canvas
import androidx.compose.foundation.background
import androidx.compose.foundation.border
import androidx.compose.foundation.clickable
import androidx.compose.foundation.gestures.detectTapGestures
import androidx.compose.foundation.gestures.detectTransformGestures
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.navigationBarsPadding
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.statusBarsPadding
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.rounded.Close
import androidx.compose.material.icons.rounded.FlashAuto
import androidx.compose.material.icons.rounded.FlashOff
import androidx.compose.material.icons.rounded.FlashOn
import androidx.compose.material.icons.rounded.PhotoLibrary
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Surface
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.DisposableEffect
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableFloatStateOf
import androidx.compose.runtime.mutableIntStateOf
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.geometry.Offset
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.drawscope.Stroke
import androidx.compose.ui.input.pointer.pointerInput
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.unit.dp
import androidx.compose.ui.viewinterop.AndroidView
import androidx.core.content.ContextCompat
import androidx.lifecycle.compose.LocalLifecycleOwner
import com.snaplink.companion.ui.theme.SnapAccent
import kotlinx.coroutines.delay
import java.io.File
import java.util.concurrent.TimeUnit

/**
 * Live CameraX document capture front-end feeding directly into DocumentScannerScreen
 * (manual 4-corner adjustment + perspective warp + filters). Also offers Gallery import.
 */
@Composable
fun LiveDocumentScannerScreen(
    forPdfMode: Boolean,
    initialUri: Uri? = null,
    onImportFromGallery: () -> Unit,
    onSendScan: (File) -> Unit,
    onAddToPdf: (Bitmap) -> Unit,
    onRunOcr: (Uri) -> Unit,
    onClose: () -> Unit,
) {
    val context = LocalContext.current
    val lifecycleOwner = LocalLifecycleOwner.current

    var capturedUri by remember(initialUri) { mutableStateOf(initialUri) }
    var flashMode by remember { mutableIntStateOf(ImageCapture.FLASH_MODE_AUTO) }
    var hasFlash by remember { mutableStateOf(false) }
    var minZoom by remember { mutableFloatStateOf(1f) }
    var maxZoom by remember { mutableFloatStateOf(1f) }
    var currentZoom by remember { mutableFloatStateOf(1f) }
    var focusPos by remember { mutableStateOf<Offset?>(null) }
    var captureError by remember { mutableStateOf<String?>(null) }
    var isCapturing by remember { mutableStateOf(false) }

    var cameraProvider by remember { mutableStateOf<ProcessCameraProvider?>(null) }
    var activeCamera by remember { mutableStateOf<Camera?>(null) }
    var captureUseCase by remember { mutableStateOf<ImageCapture?>(null) }
    val previewView = remember {
        PreviewView(context).apply {
            scaleType = PreviewView.ScaleType.FILL_CENTER
            implementationMode = PreviewView.ImplementationMode.COMPATIBLE
        }
    }

    BackHandler {
        if (capturedUri != null && initialUri == null) {
            capturedUri = null
        } else {
            onClose()
        }
    }

    LaunchedEffect(Unit) {
        val future = ProcessCameraProvider.getInstance(context)
        future.addListener(
            {
                runCatching { cameraProvider = future.get() }
                    .onFailure { captureError = "Camera unavailable: ${it.message}" }
            },
            ContextCompat.getMainExecutor(context),
        )
    }

    LaunchedEffect(cameraProvider, capturedUri) {
        val provider = cameraProvider ?: return@LaunchedEffect
        if (capturedUri != null) {
            provider.unbindAll()
            return@LaunchedEffect
        }
        runCatching {
            val preview = Preview.Builder().build().also {
                it.setSurfaceProvider(previewView.surfaceProvider)
            }
            val capture = ImageCapture.Builder()
                .setCaptureMode(ImageCapture.CAPTURE_MODE_MAXIMIZE_QUALITY)
                .setFlashMode(flashMode)
                .setTargetRotation(previewView.display?.rotation ?: Surface.ROTATION_0)
                .build()
            provider.unbindAll()
            val cam = provider.bindToLifecycle(
                lifecycleOwner,
                CameraSelector.DEFAULT_BACK_CAMERA,
                preview,
                capture,
            )
            activeCamera = cam
            captureUseCase = capture
            hasFlash = cam.cameraInfo.hasFlashUnit()
            val zs = cam.cameraInfo.zoomState.value
            minZoom = zs?.minZoomRatio ?: 1f
            maxZoom = zs?.maxZoomRatio ?: 1f
            currentZoom = zs?.zoomRatio ?: 1f
            captureError = null
        }.onFailure { captureError = "Could not start scanner camera: ${it.message}" }
    }

    LaunchedEffect(flashMode, captureUseCase) {
        captureUseCase?.flashMode = flashMode
    }

    LaunchedEffect(focusPos) {
        if (focusPos != null) {
            delay(1500)
            focusPos = null
        }
    }

    DisposableEffect(Unit) {
        onDispose { runCatching { cameraProvider?.unbindAll() } }
    }

    val activeUri = capturedUri
    if (activeUri != null) {
        DocumentScannerScreen(
            sourceUri = activeUri,
            forPdfMode = forPdfMode,
            onRetake = { capturedUri = null },
            onSendScan = onSendScan,
            onAddToPdf = onAddToPdf,
            onRunOcr = onRunOcr,
            onClose = onClose,
        )
        return
    }

    Box(modifier = Modifier.fillMaxSize().background(Color.Black)) {
        AndroidView(
            modifier = Modifier
                .fillMaxSize()
                .pointerInput(activeCamera) {
                    detectTransformGestures { _, _, z, _ ->
                        val cam = activeCamera ?: return@detectTransformGestures
                        if (z != 1f && maxZoom > minZoom) {
                            val next = (currentZoom * z).coerceIn(minZoom, maxZoom)
                            currentZoom = next
                            cam.cameraControl.setZoomRatio(next)
                        }
                    }
                }
                .pointerInput(activeCamera) {
                    detectTapGestures { pos ->
                        val cam = activeCamera ?: return@detectTapGestures
                        focusPos = pos
                        val pt = previewView.meteringPointFactory.createPoint(pos.x, pos.y)
                        val act = FocusMeteringAction.Builder(pt, FocusMeteringAction.FLAG_AF or FocusMeteringAction.FLAG_AE)
                            .setAutoCancelDuration(3, TimeUnit.SECONDS).build()
                        runCatching { cam.cameraControl.startFocusAndMetering(act) }
                    }
                },
            factory = { previewView },
        )

        focusPos?.let { p ->
            Canvas(modifier = Modifier.fillMaxSize()) {
                drawCircle(Color(0xFFFFD54F), radius = 40f, center = p, style = Stroke(width = 3f))
            }
        }

        // Top bar
        Row(
            modifier = Modifier.fillMaxWidth().statusBarsPadding().padding(horizontal = 8.dp, vertical = 6.dp),
            horizontalArrangement = Arrangement.SpaceBetween,
            verticalAlignment = Alignment.CenterVertically,
        ) {
            IconButton(onClick = onClose) { Icon(Icons.Rounded.Close, contentDescription = "Close", tint = Color.White) }
            Text(
                if (forPdfMode) "Scan PDF Page" else "Document Scanner",
                style = MaterialTheme.typography.titleMedium,
                color = Color.White,
            )
            if (hasFlash) {
                IconButton(onClick = {
                    flashMode = when (flashMode) {
                        ImageCapture.FLASH_MODE_AUTO -> ImageCapture.FLASH_MODE_ON
                        ImageCapture.FLASH_MODE_ON -> ImageCapture.FLASH_MODE_OFF
                        else -> ImageCapture.FLASH_MODE_AUTO
                    }
                }) {
                    Icon(
                        when (flashMode) {
                            ImageCapture.FLASH_MODE_ON -> Icons.Rounded.FlashOn
                            ImageCapture.FLASH_MODE_OFF -> Icons.Rounded.FlashOff
                            else -> Icons.Rounded.FlashAuto
                        },
                        contentDescription = "Flash",
                        tint = Color.White,
                    )
                }
            } else {
                Spacer(Modifier.size(48.dp))
            }
        }

        // Bottom controls
        Column(
            modifier = Modifier.align(Alignment.BottomCenter).fillMaxWidth().navigationBarsPadding().padding(22.dp),
            horizontalAlignment = Alignment.CenterHorizontally,
        ) {
            captureError?.let { err ->
                Surface(color = Color(0xCC7F1D1D), shape = RoundedCornerShape(10.dp), modifier = Modifier.padding(bottom = 8.dp)) {
                    Text(err, color = Color.White, style = MaterialTheme.typography.bodySmall, modifier = Modifier.padding(10.dp))
                }
            }
            Text(
                "Capture document clearly — adjust corners on the next step",
                color = Color.White.copy(alpha = 0.85f),
                style = MaterialTheme.typography.bodySmall,
                modifier = Modifier.padding(bottom = 14.dp),
            )
            Row(
                modifier = Modifier.fillMaxWidth(),
                horizontalArrangement = Arrangement.SpaceEvenly,
                verticalAlignment = Alignment.CenterVertically,
            ) {
                IconButton(
                    onClick = onImportFromGallery,
                    modifier = Modifier.size(48.dp).background(Color(0x66000000), CircleShape),
                ) {
                    Icon(Icons.Rounded.PhotoLibrary, contentDescription = "Import from gallery", tint = Color.White)
                }
                Box(
                    modifier = Modifier
                        .size(76.dp)
                        .clip(CircleShape)
                        .border(4.dp, Color.White, CircleShape)
                        .padding(6.dp)
                        .clip(CircleShape)
                        .background(if (isCapturing) SnapAccent else Color.White)
                        .clickable(enabled = !isCapturing) {
                            val cap = captureUseCase ?: return@clickable
                            isCapturing = true
                            val outFile = File(context.cacheDir, "doc_raw_${System.currentTimeMillis()}.jpg")
                            val opts = ImageCapture.OutputFileOptions.Builder(outFile).build()
                            cap.takePicture(
                                opts,
                                ContextCompat.getMainExecutor(context),
                                object : ImageCapture.OnImageSavedCallback {
                                    override fun onImageSaved(output: ImageCapture.OutputFileResults) {
                                        isCapturing = false
                                        capturedUri = Uri.fromFile(outFile)
                                    }

                                    override fun onError(exc: ImageCaptureException) {
                                        isCapturing = false
                                        captureError = "Scan capture failed: ${exc.message}"
                                    }
                                },
                            )
                        },
                )
                Spacer(Modifier.size(48.dp))
            }
        }
    }
}
