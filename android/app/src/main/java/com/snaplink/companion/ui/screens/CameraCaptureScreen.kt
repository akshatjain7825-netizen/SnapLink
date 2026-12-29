package com.snaplink.companion.ui.screens

import android.net.Uri
import android.view.Surface
import androidx.camera.core.AspectRatio
import androidx.camera.core.Camera
import androidx.camera.core.CameraSelector
import androidx.camera.core.FocusMeteringAction
import androidx.camera.core.ImageCapture
import androidx.camera.core.ImageCaptureException
import androidx.camera.core.Preview
import androidx.camera.lifecycle.ProcessCameraProvider
import androidx.camera.view.PreviewView
import androidx.compose.animation.AnimatedVisibility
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
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.navigationBarsPadding
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.statusBarsPadding
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.rounded.Cameraswitch
import androidx.compose.material.icons.rounded.Close
import androidx.compose.material.icons.rounded.Exposure
import androidx.compose.material.icons.rounded.FlashAuto
import androidx.compose.material.icons.rounded.FlashOff
import androidx.compose.material.icons.rounded.FlashOn
import androidx.compose.material.icons.rounded.GridOff
import androidx.compose.material.icons.rounded.GridOn
import androidx.compose.material.icons.rounded.PhotoLibrary
import androidx.compose.material.icons.rounded.Timer
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Slider
import androidx.compose.material3.SliderDefaults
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
import androidx.compose.runtime.rememberCoroutineScope
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.geometry.Offset
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.drawscope.Stroke
import androidx.compose.ui.input.pointer.pointerInput
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import androidx.compose.ui.viewinterop.AndroidView
import androidx.core.content.ContextCompat
import androidx.lifecycle.compose.LocalLifecycleOwner
import com.snaplink.companion.core.ConnectionStatus
import com.snaplink.companion.ui.theme.SnapAccent
import com.snaplink.companion.ui.theme.SnapDanger
import com.snaplink.companion.ui.theme.SnapSuccess
import com.snaplink.companion.ui.theme.SnapWarning
import kotlinx.coroutines.delay
import kotlinx.coroutines.launch
import java.io.File
import java.util.concurrent.TimeUnit
import kotlin.math.roundToInt

@Composable
fun CameraCaptureScreen(
    connectionStatus: ConnectionStatus,
    autoReturnToCamera: Boolean,
    onOpenGallery: () -> Unit,
    onSendPhotoFile: (File, Boolean, (Boolean, Long?) -> Unit) -> Unit,
    onClose: () -> Unit,
) {
    val context = LocalContext.current
    val lifecycleOwner = LocalLifecycleOwner.current
    val scope = rememberCoroutineScope()

    var capturedFile by remember { mutableStateOf<File?>(null) }
    var captureError by remember { mutableStateOf<String?>(null) }
    var lensFacing by remember { mutableIntStateOf(CameraSelector.LENS_FACING_BACK) }
    var hasFrontCamera by remember { mutableStateOf(false) }
    var hasBackCamera by remember { mutableStateOf(true) }
    var hasFlash by remember { mutableStateOf(false) }
    var flashMode by remember { mutableIntStateOf(ImageCapture.FLASH_MODE_AUTO) }
    var showGrid by remember { mutableStateOf(false) }
    var timerSeconds by remember { mutableIntStateOf(0) }
    var countdownRemaining by remember { mutableIntStateOf(0) }
    var aspectRatio by remember { mutableIntStateOf(AspectRatio.RATIO_4_3) }

    var minZoom by remember { mutableFloatStateOf(1f) }
    var maxZoom by remember { mutableFloatStateOf(1f) }
    var currentZoom by remember { mutableFloatStateOf(1f) }
    var supportsExposure by remember { mutableStateOf(false) }
    var exposureMin by remember { mutableIntStateOf(0) }
    var exposureMax by remember { mutableIntStateOf(0) }
    var exposureIndex by remember { mutableIntStateOf(0) }
    var showExposureSlider by remember { mutableStateOf(false) }
    var focusTapPos by remember { mutableStateOf<Offset?>(null) }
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

    // Initialize CameraProvider once
    LaunchedEffect(Unit) {
        val future = ProcessCameraProvider.getInstance(context)
        future.addListener(
            {
                runCatching {
                    val provider = future.get()
                    cameraProvider = provider
                    hasBackCamera = provider.hasCamera(CameraSelector.DEFAULT_BACK_CAMERA)
                    hasFrontCamera = provider.hasCamera(CameraSelector.DEFAULT_FRONT_CAMERA)
                    if (!hasBackCamera && hasFrontCamera) {
                        lensFacing = CameraSelector.LENS_FACING_FRONT
                    }
                }.onFailure { exc ->
                    captureError = "Camera unavailable: ${exc.message}"
                }
            },
            ContextCompat.getMainExecutor(context),
        )
    }

    // Properly bind/unbind ONLY when camera lens, aspect ratio, or active preview state changes
    LaunchedEffect(cameraProvider, lensFacing, aspectRatio, capturedFile) {
        val provider = cameraProvider ?: return@LaunchedEffect
        if (capturedFile != null) {
            provider.unbindAll()
            return@LaunchedEffect
        }
        runCatching {
            val preview = Preview.Builder()
                .setTargetAspectRatio(aspectRatio)
                .build()
                .also { it.setSurfaceProvider(previewView.surfaceProvider) }

            val capture = ImageCapture.Builder()
                .setCaptureMode(ImageCapture.CAPTURE_MODE_MAXIMIZE_QUALITY)
                .setTargetAspectRatio(aspectRatio)
                .setFlashMode(flashMode)
                .setTargetRotation(previewView.display?.rotation ?: Surface.ROTATION_0)
                .build()

            val selector = CameraSelector.Builder().requireLensFacing(lensFacing).build()
            provider.unbindAll()
            val cam = provider.bindToLifecycle(lifecycleOwner, selector, preview, capture)
            activeCamera = cam
            captureUseCase = capture

            hasFlash = cam.cameraInfo.hasFlashUnit()
            val zoomState = cam.cameraInfo.zoomState.value
            minZoom = zoomState?.minZoomRatio ?: 1f
            maxZoom = zoomState?.maxZoomRatio ?: 1f
            currentZoom = zoomState?.zoomRatio ?: 1f

            val expState = cam.cameraInfo.exposureState
            supportsExposure = expState.isExposureCompensationSupported
            exposureMin = expState.exposureCompensationRange.lower
            exposureMax = expState.exposureCompensationRange.upper
            exposureIndex = expState.exposureCompensationIndex
            captureError = null
        }.onFailure { exc ->
            captureError = "Could not start camera: ${exc.message}"
        }
    }

    // Update flash mode dynamically without rebinding
    LaunchedEffect(flashMode, captureUseCase) {
        captureUseCase?.flashMode = flashMode
    }

    // Auto-dismiss focus indicator ring
    LaunchedEffect(focusTapPos) {
        if (focusTapPos != null) {
            delay(1500)
            focusTapPos = null
        }
    }

    DisposableEffect(Unit) {
        onDispose {
            runCatching { cameraProvider?.unbindAll() }
        }
    }

    fun takePhotoNow() {
        val capture = captureUseCase ?: run {
            captureError = "Camera is still initializing. Please try again."
            return
        }
        if (isCapturing) return
        isCapturing = true
        captureError = null

        val outFile = File(context.cacheDir, "snap_${System.currentTimeMillis()}.jpg")
        // Ensure front camera saved photograph is NEVER horizontally mirrored (readable text!)
        val metadata = ImageCapture.Metadata().apply {
            isReversedHorizontal = false
        }
        val opts = ImageCapture.OutputFileOptions.Builder(outFile)
            .setMetadata(metadata)
            .build()

        capture.takePicture(
            opts,
            ContextCompat.getMainExecutor(context),
            object : ImageCapture.OnImageSavedCallback {
                override fun onImageSaved(output: ImageCapture.OutputFileResults) {
                    isCapturing = false
                    if (outFile.exists() && outFile.length() > 0L) {
                        capturedFile = outFile
                    } else {
                        captureError = "Captured image file was empty. Please retake."
                    }
                }

                override fun onError(exc: ImageCaptureException) {
                    isCapturing = false
                    captureError = "Capture failed: ${exc.message ?: "Unknown error"}"
                }
            },
        )
    }

    val currentFile = capturedFile
    if (currentFile != null) {
        PhotoEditorScreen(
            sourceUri = Uri.fromFile(currentFile),
            originalFile = currentFile,
            allowRetake = true,
            sendLabel = "Send to Laptop",
            onRetake = {
                capturedFile = null
            },
            onSendFile = { file, edited, onResult ->
                onSendPhotoFile(file, edited) { ok, dur ->
                    onResult(ok, dur)
                    if (ok) {
                        if (autoReturnToCamera) {
                            capturedFile = null
                        } else {
                            onClose()
                        }
                    }
                }
            },
            onClose = onClose,
        )
        return
    }

    // Supported zoom presets derived strictly from CameraX ZoomState
    val zoomPresets = remember(minZoom, maxZoom) {
        buildList {
            if (minZoom <= 0.65f) add(0.5f.coerceAtLeast(minZoom))
            add(1f.coerceIn(minZoom, maxZoom))
            if (maxZoom >= 2f) add(2f)
            if (maxZoom >= 3f) add(3f)
        }.distinctBy { (it * 10).roundToInt() }
    }

    Box(modifier = Modifier.fillMaxSize().background(Color.Black)) {
        AndroidView(
            modifier = Modifier
                .fillMaxSize()
                .pointerInput(activeCamera) {
                    detectTransformGestures { _, _, zoomChange, _ ->
                        val cam = activeCamera ?: return@detectTransformGestures
                        if (zoomChange != 1f && maxZoom > minZoom) {
                            val next = (currentZoom * zoomChange).coerceIn(minZoom, maxZoom)
                            currentZoom = next
                            cam.cameraControl.setZoomRatio(next)
                        }
                    }
                }
                .pointerInput(activeCamera) {
                    detectTapGestures { pos ->
                        val cam = activeCamera ?: return@detectTapGestures
                        focusTapPos = pos
                        val point = previewView.meteringPointFactory.createPoint(pos.x, pos.y)
                        val action = FocusMeteringAction.Builder(
                            point,
                            FocusMeteringAction.FLAG_AF or FocusMeteringAction.FLAG_AE,
                        ).setAutoCancelDuration(3, TimeUnit.SECONDS).build()
                        runCatching { cam.cameraControl.startFocusAndMetering(action) }
                    }
                },
            factory = { previewView },
        )

        // Optional rule-of-thirds grid overlay
        if (showGrid) {
            Canvas(modifier = Modifier.fillMaxSize()) {
                val c = Color.White.copy(alpha = 0.35f)
                drawLine(c, Offset(size.width / 3f, 0f), Offset(size.width / 3f, size.height), 1.5f)
                drawLine(c, Offset(size.width * 2f / 3f, 0f), Offset(size.width * 2f / 3f, size.height), 1.5f)
                drawLine(c, Offset(0f, size.height / 3f), Offset(size.width, size.height / 3f), 1.5f)
                drawLine(c, Offset(0f, size.height * 2f / 3f), Offset(size.width, size.height * 2f / 3f), 1.5f)
            }
        }

        // Tap-to-focus ring
        focusTapPos?.let { p ->
            Canvas(modifier = Modifier.fillMaxSize()) {
                drawCircle(Color(0xFFFFD54F), radius = 42f, center = p, style = Stroke(width = 3f))
            }
        }

        // Timer countdown overlay
        if (countdownRemaining > 0) {
            Text(
                text = countdownRemaining.toString(),
                color = Color.White,
                fontSize = 84.sp,
                fontWeight = FontWeight.Bold,
                modifier = Modifier.align(Alignment.Center),
            )
        }

        // Top bar controls
        Row(
            modifier = Modifier
                .fillMaxWidth()
                .statusBarsPadding()
                .padding(horizontal = 8.dp, vertical = 6.dp),
            verticalAlignment = Alignment.CenterVertically,
            horizontalArrangement = Arrangement.SpaceBetween,
        ) {
            Row(verticalAlignment = Alignment.CenterVertically) {
                IconButton(onClick = onClose) {
                    Icon(Icons.Rounded.Close, contentDescription = "Close", tint = Color.White)
                }
                val dotColor = when (connectionStatus) {
                    ConnectionStatus.CONNECTED -> SnapSuccess
                    ConnectionStatus.CONNECTING -> SnapWarning
                    else -> SnapDanger
                }
                Box(modifier = Modifier.size(10.dp).clip(CircleShape).background(dotColor))
            }
            Row(verticalAlignment = Alignment.CenterVertically) {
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
                            contentDescription = "Flash mode",
                            tint = if (flashMode == ImageCapture.FLASH_MODE_OFF) Color.White else Color(0xFFFFD54F),
                        )
                    }
                }
                IconButton(onClick = {
                    timerSeconds = when (timerSeconds) {
                        0 -> 3
                        3 -> 10
                        else -> 0
                    }
                }) {
                    Row(verticalAlignment = Alignment.CenterVertically) {
                        Icon(Icons.Rounded.Timer, contentDescription = "Timer", tint = if (timerSeconds > 0) SnapAccent else Color.White)
                        if (timerSeconds > 0) {
                            Text("${timerSeconds}s", color = SnapAccent, fontSize = 11.sp, fontWeight = FontWeight.Bold)
                        }
                    }
                }
                IconButton(onClick = { showGrid = !showGrid }) {
                    Icon(if (showGrid) Icons.Rounded.GridOn else Icons.Rounded.GridOff, contentDescription = "Grid", tint = Color.White)
                }
                if (supportsExposure) {
                    IconButton(onClick = { showExposureSlider = !showExposureSlider }) {
                        Icon(Icons.Rounded.Exposure, contentDescription = "Exposure", tint = if (exposureIndex != 0) SnapAccent else Color.White)
                    }
                }
                Text(
                    if (aspectRatio == AspectRatio.RATIO_4_3) "4:3" else "16:9",
                    color = Color.White,
                    fontSize = 12.sp,
                    fontWeight = FontWeight.SemiBold,
                    modifier = Modifier
                        .clip(RoundedCornerShape(8.dp))
                        .background(Color(0x66000000))
                        .clickable {
                            aspectRatio = if (aspectRatio == AspectRatio.RATIO_4_3)
                                AspectRatio.RATIO_16_9 else AspectRatio.RATIO_4_3
                        }
                        .padding(horizontal = 8.dp, vertical = 4.dp),
                )
            }
        }

        // Bottom controls
        Column(
            modifier = Modifier
                .align(Alignment.BottomCenter)
                .fillMaxWidth()
                .navigationBarsPadding()
                .padding(bottom = 22.dp, start = 20.dp, end = 20.dp),
            horizontalAlignment = Alignment.CenterHorizontally,
        ) {
            captureError?.let { err ->
                Surface(color = Color(0xCC7F1D1D), shape = RoundedCornerShape(10.dp), modifier = Modifier.padding(bottom = 10.dp)) {
                    Text(err, color = Color.White, style = MaterialTheme.typography.bodySmall, modifier = Modifier.padding(horizontal = 12.dp, vertical = 8.dp))
                }
            }

            AnimatedVisibility(visible = showExposureSlider && supportsExposure) {
                Row(
                    modifier = Modifier
                        .fillMaxWidth()
                        .padding(horizontal = 12.dp, vertical = 6.dp)
                        .background(Color(0x99000000), RoundedCornerShape(12.dp))
                        .padding(horizontal = 12.dp, vertical = 4.dp),
                    verticalAlignment = Alignment.CenterVertically,
                ) {
                    Text("EV $exposureIndex", color = Color.White, fontSize = 12.sp, modifier = Modifier.width(44.dp))
                    Slider(
                        value = exposureIndex.toFloat(),
                        onValueChange = { v ->
                            val idx = v.roundToInt().coerceIn(exposureMin, exposureMax)
                            exposureIndex = idx
                            activeCamera?.cameraControl?.setExposureCompensationIndex(idx)
                        },
                        valueRange = exposureMin.toFloat()..exposureMax.toFloat(),
                        colors = SliderDefaults.colors(thumbColor = SnapAccent, activeTrackColor = SnapAccent),
                        modifier = Modifier.weight(1f),
                    )
                }
            }

            if (zoomPresets.size > 1) {
                Row(
                    modifier = Modifier
                        .background(Color(0x88000000), CircleShape)
                        .padding(horizontal = 6.dp, vertical = 4.dp),
                    horizontalArrangement = Arrangement.spacedBy(6.dp),
                ) {
                    zoomPresets.forEach { ratio ->
                        val selected = kotlin.math.abs(currentZoom - ratio) < 0.15f
                        val label = if (ratio == 1f || ratio == 2f || ratio == 3f) "${ratio.toInt()}×" else "${"%.1f".format(ratio)}×"
                        Text(
                            label,
                            color = if (selected) Color.Black else Color.White,
                            fontSize = 12.sp,
                            fontWeight = FontWeight.SemiBold,
                            modifier = Modifier
                                .clip(CircleShape)
                                .background(if (selected) Color.White else Color.Transparent)
                                .clickable {
                                    currentZoom = ratio
                                    activeCamera?.cameraControl?.setZoomRatio(ratio)
                                }
                                .padding(horizontal = 10.dp, vertical = 4.dp),
                        )
                    }
                }
                Spacer(Modifier.height(14.dp))
            }

            Row(
                modifier = Modifier.fillMaxWidth(),
                horizontalArrangement = Arrangement.SpaceEvenly,
                verticalAlignment = Alignment.CenterVertically,
            ) {
                IconButton(
                    onClick = onOpenGallery,
                    modifier = Modifier.size(48.dp).background(Color(0x66000000), CircleShape),
                ) {
                    Icon(Icons.Rounded.PhotoLibrary, contentDescription = "Gallery", tint = Color.White)
                }

                Box(
                    modifier = Modifier
                        .size(76.dp)
                        .clip(CircleShape)
                        .border(4.dp, Color.White, CircleShape)
                        .padding(6.dp)
                        .clip(CircleShape)
                        .background(if (isCapturing || countdownRemaining > 0) SnapAccent else Color.White)
                        .clickable(enabled = !isCapturing && countdownRemaining == 0) {
                            if (timerSeconds > 0) {
                                scope.launch {
                                    for (s in timerSeconds downTo 1) {
                                        countdownRemaining = s
                                        delay(1000)
                                    }
                                    countdownRemaining = 0
                                    takePhotoNow()
                                }
                            } else {
                                takePhotoNow()
                            }
                        },
                )

                IconButton(
                    enabled = hasFrontCamera && hasBackCamera,
                    onClick = {
                        lensFacing = if (lensFacing == CameraSelector.LENS_FACING_BACK)
                            CameraSelector.LENS_FACING_FRONT else CameraSelector.LENS_FACING_BACK
                    },
                    modifier = Modifier.size(48.dp).background(Color(0x66000000), CircleShape),
                ) {
                    Icon(
                        Icons.Rounded.Cameraswitch,
                        contentDescription = "Switch camera",
                        tint = if (hasFrontCamera && hasBackCamera) Color.White else Color.Gray,
                    )
                }
            }
        }
    }
}
