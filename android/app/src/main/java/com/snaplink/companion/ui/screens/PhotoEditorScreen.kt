package com.snaplink.companion.ui.screens

import android.graphics.Bitmap
import android.graphics.PointF
import android.graphics.RectF
import android.net.Uri
import androidx.compose.foundation.Canvas
import androidx.compose.foundation.Image
import androidx.compose.foundation.background
import androidx.compose.foundation.border
import androidx.compose.foundation.clickable
import androidx.compose.foundation.gestures.detectDragGestures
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
import androidx.compose.foundation.lazy.LazyRow
import androidx.compose.foundation.lazy.items
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.automirrored.rounded.Redo
import androidx.compose.material.icons.automirrored.rounded.RotateLeft
import androidx.compose.material.icons.automirrored.rounded.RotateRight
import androidx.compose.material.icons.automirrored.rounded.Send
import androidx.compose.material.icons.automirrored.rounded.Undo
import androidx.compose.material.icons.rounded.Close
import androidx.compose.material.icons.rounded.Compare
import androidx.compose.material.icons.rounded.Flip
import androidx.compose.material.icons.rounded.Refresh
import androidx.compose.material.icons.rounded.RestartAlt
import androidx.compose.material3.AlertDialog
import androidx.compose.material3.Button
import androidx.compose.material3.ButtonDefaults
import androidx.compose.material3.CircularProgressIndicator
import androidx.compose.material3.FilterChip
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.OutlinedButton
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.Slider
import androidx.compose.material3.Surface
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableFloatStateOf
import androidx.compose.runtime.mutableStateListOf
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberCoroutineScope
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.geometry.Offset
import androidx.compose.ui.geometry.Size
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.Path
import androidx.compose.ui.graphics.asImageBitmap
import androidx.compose.ui.graphics.drawscope.Stroke
import androidx.compose.ui.graphics.toArgb
import androidx.compose.ui.input.pointer.pointerInput
import androidx.compose.ui.layout.ContentScale
import androidx.compose.ui.layout.onSizeChanged
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.unit.IntSize
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import com.snaplink.companion.document.AnnotationElement
import com.snaplink.companion.document.AnnotationTool
import com.snaplink.companion.document.CropAspect
import com.snaplink.companion.document.DocumentProcessor
import com.snaplink.companion.document.FullEditState
import com.snaplink.companion.document.ImageAdjustments
import com.snaplink.companion.document.ImageTransform
import com.snaplink.companion.document.NormalizedRect
import com.snaplink.companion.document.PrivacyMode
import com.snaplink.companion.ui.theme.SnapAccent
import kotlinx.coroutines.launch
import java.io.File
import kotlin.math.hypot

private enum class EditorTab(val label: String) {
    CROP("Crop"),
    ADJUST("Adjust"),
    DRAW("Draw"),
    PRIVACY("Privacy"),
}

private enum class AdjustParam(val label: String, val range: ClosedFloatingPointRange<Float>) {
    BRIGHTNESS("Bright", -100f..100f),
    CONTRAST("Contrast", 0.5f..2.0f),
    SATURATION("Sat", 0f..2.0f),
    EXPOSURE("Exposure", -2f..2f),
    WARMTH("Warmth", -1f..1f),
    HIGHLIGHTS("Highlights", -1f..1f),
    SHADOWS("Shadows", -1f..1f),
    SHARPNESS("Sharp", 0f..1f),
}

private val SWATCH_COLORS = listOf(
    Color(0xFF7C6AF7),
    Color.White,
    Color.Black,
    Color(0xFFEF4444),
    Color(0xFFF59E0B),
    Color(0xFF22C55E),
    Color(0xFF3B82F6),
)

@Composable
fun PhotoEditorScreen(
    sourceUri: Uri,
    originalFile: File? = null,
    allowRetake: Boolean = false,
    sendLabel: String = "Send",
    onRetake: (() -> Unit)? = null,
    onSendFile: (File, Boolean, (Boolean, Long?) -> Unit) -> Unit,
    onClose: () -> Unit,
) {
    val context = LocalContext.current
    val scope = rememberCoroutineScope()

    var basePreviewBmp by remember { mutableStateOf<Bitmap?>(null) }
    var renderedPreviewBmp by remember { mutableStateOf<Bitmap?>(null) }
    var showOriginalBeforeAfter by remember { mutableStateOf(false) }

    var editState by remember { mutableStateOf(FullEditState()) }
    val undoStack = remember { mutableStateListOf<FullEditState>() }
    val redoStack = remember { mutableStateListOf<FullEditState>() }

    var activeTab by remember { mutableStateOf(EditorTab.CROP) }
    var activeAdjust by remember { mutableStateOf(AdjustParam.BRIGHTNESS) }
    var activeTool by remember { mutableStateOf(AnnotationTool.PEN) }
    var selectedColor by remember { mutableStateOf(SWATCH_COLORS[0]) }
    var strokeRatio by remember { mutableFloatStateOf(0.009f) }
    var textSizeRatio by remember { mutableFloatStateOf(0.045f) }
    var blurIntensity by remember { mutableFloatStateOf(0.6f) }

    var boxSize by remember { mutableStateOf(IntSize.Zero) }
    var livePoints by remember { mutableStateOf<List<PointF>>(emptyList()) }
    var dragStart by remember { mutableStateOf<PointF?>(null) }
    var dragEnd by remember { mutableStateOf<PointF?>(null) }
    var pendingTextPos by remember { mutableStateOf<PointF?>(null) }
    var textDraft by remember { mutableStateOf("") }

    var sending by remember { mutableStateOf(false) }
    var sendError by remember { mutableStateOf<String?>(null) }

    fun pushUndo(next: FullEditState) {
        undoStack.add(editState)
        redoStack.clear()
        editState = next
    }

    LaunchedEffect(sourceUri) {
        basePreviewBmp = runCatching { DocumentProcessor.loadBitmap(context, sourceUri, 1600) }.getOrNull()
    }

    LaunchedEffect(basePreviewBmp, editState) {
        val base = basePreviewBmp ?: return@LaunchedEffect
        renderedPreviewBmp = if (!editState.hasEdits()) {
            base
        } else {
            runCatching { DocumentProcessor.renderFullEdits(base, editState) }.getOrDefault(base)
        }
    }

    fun applyAspectCrop(aspect: CropAspect) {
        val bmp = basePreviewBmp ?: return
        val ratio = aspect.ratio
        if (ratio == null) {
            pushUndo(editState.copy(transform = editState.transform.copy(cropNormalized = NormalizedRect())))
            return
        }
        val imgRatio = bmp.width.toFloat() / bmp.height.toFloat()
        val rect = if (imgRatio > ratio) {
            val w = ratio / imgRatio
            val left = (1f - w) / 2f
            NormalizedRect(left, 0f, left + w, 1f)
        } else {
            val h = imgRatio / ratio
            val top = (1f - h) / 2f
            NormalizedRect(0f, top, 1f, top + h)
        }
        pushUndo(editState.copy(transform = editState.transform.copy(cropNormalized = rect)))
    }

    Surface(modifier = Modifier.fillMaxSize(), color = Color(0xFF090A0D)) {
        Column(modifier = Modifier.fillMaxSize().statusBarsPadding().navigationBarsPadding()) {
            // Top bar
            Row(
                modifier = Modifier.fillMaxWidth().padding(horizontal = 6.dp, vertical = 4.dp),
                horizontalArrangement = Arrangement.SpaceBetween,
                verticalAlignment = Alignment.CenterVertically,
            ) {
                IconButton(onClick = onClose, enabled = !sending) {
                    Icon(Icons.Rounded.Close, contentDescription = "Close", tint = Color.White)
                }
                Row {
                    IconButton(
                        enabled = undoStack.isNotEmpty() && !sending,
                        onClick = {
                            redoStack.add(editState)
                            editState = undoStack.removeAt(undoStack.lastIndex)
                        },
                    ) { Icon(Icons.AutoMirrored.Rounded.Undo, contentDescription = "Undo", tint = Color.White) }
                    IconButton(
                        enabled = redoStack.isNotEmpty() && !sending,
                        onClick = {
                            undoStack.add(editState)
                            editState = redoStack.removeAt(redoStack.lastIndex)
                        },
                    ) { Icon(Icons.AutoMirrored.Rounded.Redo, contentDescription = "Redo", tint = Color.White) }
                    IconButton(
                        enabled = editState.hasEdits() && !sending,
                        onClick = { showOriginalBeforeAfter = !showOriginalBeforeAfter },
                    ) {
                        Icon(
                            Icons.Rounded.Compare,
                            contentDescription = "Before/After",
                            tint = if (showOriginalBeforeAfter) SnapAccent else Color.White,
                        )
                    }
                    IconButton(
                        enabled = editState.hasEdits() && !sending,
                        onClick = { pushUndo(FullEditState()) },
                    ) { Icon(Icons.Rounded.RestartAlt, contentDescription = "Reset all", tint = Color.White) }
                }
            }

            // Canvas Preview Area
            Box(
                modifier = Modifier
                    .weight(1f)
                    .fillMaxWidth()
                    .padding(horizontal = 8.dp)
                    .background(Color.Black, RoundedCornerShape(14.dp))
                    .onSizeChanged { boxSize = it },
                contentAlignment = Alignment.Center,
            ) {
                val bmp = if (showOriginalBeforeAfter) basePreviewBmp else renderedPreviewBmp
                if (bmp == null) {
                    CircularProgressIndicator(color = SnapAccent)
                } else {
                    Image(
                        bitmap = bmp.asImageBitmap(),
                        contentDescription = "Preview",
                        contentScale = ContentScale.Fit,
                        modifier = Modifier.fillMaxSize(),
                    )
                    if ((activeTab == EditorTab.DRAW || activeTab == EditorTab.PRIVACY) && !showOriginalBeforeAfter && boxSize.width > 0 && boxSize.height > 0) {
                        Canvas(
                            modifier = Modifier
                                .fillMaxSize()
                                .pointerInput(activeTool, selectedColor, strokeRatio, blurIntensity) {
                                    detectDragGestures(
                                        onDragStart = { start ->
                                            val p = PointF((start.x / boxSize.width).coerceIn(0f, 1f), (start.y / boxSize.height).coerceIn(0f, 1f))
                                            if (activeTool == AnnotationTool.TEXT) {
                                                pendingTextPos = p
                                            } else if (activeTool == AnnotationTool.ERASER) {
                                                val kept = editState.annotations.filterNot { el ->
                                                    when (el) {
                                                        is AnnotationElement.Stroke -> el.points.any { hypot(it.x - p.x, it.y - p.y) < 0.06f }
                                                        is AnnotationElement.Line -> hypot(el.start.x - p.x, el.start.y - p.y) < 0.08f
                                                        is AnnotationElement.Shape -> el.rect.contains(p.x, p.y)
                                                        is AnnotationElement.PrivacyMask -> el.rect.contains(p.x, p.y)
                                                        is AnnotationElement.Label -> hypot(el.pos.x - p.x, el.pos.y - p.y) < 0.1f
                                                    }
                                                }
                                                if (kept.size != editState.annotations.size) {
                                                    pushUndo(editState.copy(annotations = kept))
                                                }
                                            } else {
                                                dragStart = p
                                                dragEnd = p
                                                livePoints = listOf(p)
                                            }
                                        },
                                        onDrag = { change, _ ->
                                            change.consume()
                                            val p = PointF((change.position.x / boxSize.width).coerceIn(0f, 1f), (change.position.y / boxSize.height).coerceIn(0f, 1f))
                                            dragEnd = p
                                            if (activeTool == AnnotationTool.PEN || activeTool == AnnotationTool.HIGHLIGHT) {
                                                livePoints = livePoints + p
                                            }
                                        },
                                        onDragEnd = {
                                            val s = dragStart
                                            val e = dragEnd
                                            val newEl: AnnotationElement? = when (activeTool) {
                                                AnnotationTool.PEN -> if (livePoints.size > 1)
                                                    AnnotationElement.Stroke(livePoints, selectedColor.toArgb(), strokeRatio, false) else null
                                                AnnotationTool.HIGHLIGHT -> if (livePoints.size > 1)
                                                    AnnotationElement.Stroke(livePoints, selectedColor.toArgb(), strokeRatio * 3.2f, true) else null
                                                AnnotationTool.LINE -> if (s != null && e != null)
                                                    AnnotationElement.Line(s, e, selectedColor.toArgb(), strokeRatio, false) else null
                                                AnnotationTool.ARROW -> if (s != null && e != null)
                                                    AnnotationElement.Line(s, e, selectedColor.toArgb(), strokeRatio, true) else null
                                                AnnotationTool.RECT -> if (s != null && e != null)
                                                    AnnotationElement.Shape(RectF(minOf(s.x, e.x), minOf(s.y, e.y), maxOf(s.x, e.x), maxOf(s.y, e.y)), selectedColor.toArgb(), strokeRatio, false) else null
                                                AnnotationTool.CIRCLE -> if (s != null && e != null)
                                                    AnnotationElement.Shape(RectF(minOf(s.x, e.x), minOf(s.y, e.y), maxOf(s.x, e.x), maxOf(s.y, e.y)), selectedColor.toArgb(), strokeRatio, true) else null
                                                AnnotationTool.BLUR -> if (s != null && e != null)
                                                    AnnotationElement.PrivacyMask(RectF(minOf(s.x, e.x), minOf(s.y, e.y), maxOf(s.x, e.x), maxOf(s.y, e.y)), PrivacyMode.BLUR, blurIntensity) else null
                                                AnnotationTool.PIXELATE -> if (s != null && e != null)
                                                    AnnotationElement.PrivacyMask(RectF(minOf(s.x, e.x), minOf(s.y, e.y), maxOf(s.x, e.x), maxOf(s.y, e.y)), PrivacyMode.PIXELATE, blurIntensity) else null
                                                AnnotationTool.REDACT -> if (s != null && e != null)
                                                    AnnotationElement.PrivacyMask(RectF(minOf(s.x, e.x), minOf(s.y, e.y), maxOf(s.x, e.x), maxOf(s.y, e.y)), PrivacyMode.OPAQUE, 1f) else null
                                                else -> null
                                            }
                                            if (newEl != null) {
                                                pushUndo(editState.copy(annotations = editState.annotations + newEl))
                                            }
                                            livePoints = emptyList()
                                            dragStart = null
                                            dragEnd = null
                                        },
                                    )
                                },
                        ) {
                            // Live drag guide
                            if (livePoints.size > 1) {
                                val path = Path().apply {
                                    moveTo(livePoints[0].x * size.width, livePoints[0].y * size.height)
                                    for (i in 1 until livePoints.size) lineTo(livePoints[i].x * size.width, livePoints[i].y * size.height)
                                }
                                drawPath(path, color = selectedColor, style = Stroke(width = 6f))
                            } else if (dragStart != null && dragEnd != null) {
                                val s = dragStart!!
                                val e = dragEnd!!
                                drawRect(
                                    color = SnapAccent,
                                    topLeft = Offset(minOf(s.x, e.x) * size.width, minOf(s.y, e.y) * size.height),
                                    size = Size(kotlin.math.abs(e.x - s.x) * size.width, kotlin.math.abs(e.y - s.y) * size.height),
                                    style = Stroke(width = 3f),
                                )
                            }
                        }
                    }
                    if (showOriginalBeforeAfter) {
                        Surface(
                            color = Color(0xBB000000),
                            shape = RoundedCornerShape(8.dp),
                            modifier = Modifier.align(Alignment.TopStart).padding(10.dp),
                        ) {
                            Text("ORIGINAL", color = Color.White, fontSize = 11.sp, fontWeight = FontWeight.Bold, modifier = Modifier.padding(horizontal = 8.dp, vertical = 4.dp))
                        }
                    }
                }
            }

            // Tool controls tray
            Column(modifier = Modifier.fillMaxWidth().background(Color(0xFF12141A)).padding(12.dp)) {
                sendError?.let { err ->
                    Text(err, color = Color(0xFFFCA5A5), style = MaterialTheme.typography.bodySmall, modifier = Modifier.padding(bottom = 6.dp))
                }

                when (activeTab) {
                    EditorTab.CROP -> {
                        LazyRow(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                            items(CropAspect.entries) { aspect ->
                                FilterChip(selected = false, onClick = { applyAspectCrop(aspect) }, label = { Text(aspect.label) })
                            }
                        }
                        Spacer(Modifier.height(6.dp))
                        Row(horizontalArrangement = Arrangement.SpaceEvenly, modifier = Modifier.fillMaxWidth()) {
                            TextButton(onClick = {
                                pushUndo(editState.copy(transform = editState.transform.copy(rotationSteps90 = (editState.transform.rotationSteps90 + 3) % 4)))
                            }) {
                                Icon(Icons.AutoMirrored.Rounded.RotateLeft, contentDescription = null, modifier = Modifier.size(18.dp))
                                Text(" 90° L")
                            }
                            TextButton(onClick = {
                                pushUndo(editState.copy(transform = editState.transform.copy(rotationSteps90 = (editState.transform.rotationSteps90 + 1) % 4)))
                            }) {
                                Icon(Icons.AutoMirrored.Rounded.RotateRight, contentDescription = null, modifier = Modifier.size(18.dp))
                                Text(" 90° R")
                            }
                            TextButton(onClick = {
                                pushUndo(editState.copy(transform = editState.transform.copy(flipHorizontal = !editState.transform.flipHorizontal)))
                            }) {
                                Icon(Icons.Rounded.Flip, contentDescription = null, modifier = Modifier.size(18.dp))
                                Text(" Flip H")
                            }
                            TextButton(onClick = {
                                pushUndo(editState.copy(transform = ImageTransform()))
                            }) { Text("Reset") }
                        }
                        Row(verticalAlignment = Alignment.CenterVertically) {
                            Text("Straighten", color = Color.LightGray, fontSize = 12.sp, modifier = Modifier.width(68.dp))
                            Slider(
                                value = editState.transform.straightenDeg,
                                onValueChange = { deg ->
                                    editState = editState.copy(transform = editState.transform.copy(straightenDeg = deg))
                                },
                                valueRange = -30f..30f,
                                modifier = Modifier.weight(1f),
                            )
                        }
                    }

                    EditorTab.ADJUST -> {
                        LazyRow(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                            items(AdjustParam.entries) { p ->
                                FilterChip(selected = activeAdjust == p, onClick = { activeAdjust = p }, label = { Text(p.label) })
                            }
                            item {
                                FilterChip(
                                    selected = editState.adjustments.grayscale,
                                    onClick = { pushUndo(editState.copy(adjustments = editState.adjustments.copy(grayscale = !editState.adjustments.grayscale))) },
                                    label = { Text("Grayscale") },
                                )
                            }
                        }
                        val adj = editState.adjustments
                        val curVal = when (activeAdjust) {
                            AdjustParam.BRIGHTNESS -> adj.brightness
                            AdjustParam.CONTRAST -> adj.contrast
                            AdjustParam.SATURATION -> adj.saturation
                            AdjustParam.EXPOSURE -> adj.exposureEv
                            AdjustParam.WARMTH -> adj.warmth
                            AdjustParam.HIGHLIGHTS -> adj.highlights
                            AdjustParam.SHADOWS -> adj.shadows
                            AdjustParam.SHARPNESS -> adj.sharpness
                        }
                        Row(verticalAlignment = Alignment.CenterVertically) {
                            Text("${activeAdjust.label} ${"%.2f".format(curVal)}", color = Color.LightGray, fontSize = 12.sp, modifier = Modifier.width(96.dp))
                            Slider(
                                value = curVal,
                                valueRange = activeAdjust.range,
                                onValueChange = { v ->
                                    val next = when (activeAdjust) {
                                        AdjustParam.BRIGHTNESS -> adj.copy(brightness = v)
                                        AdjustParam.CONTRAST -> adj.copy(contrast = v)
                                        AdjustParam.SATURATION -> adj.copy(saturation = v)
                                        AdjustParam.EXPOSURE -> adj.copy(exposureEv = v)
                                        AdjustParam.WARMTH -> adj.copy(warmth = v)
                                        AdjustParam.HIGHLIGHTS -> adj.copy(highlights = v)
                                        AdjustParam.SHADOWS -> adj.copy(shadows = v)
                                        AdjustParam.SHARPNESS -> adj.copy(sharpness = v)
                                    }
                                    editState = editState.copy(adjustments = next)
                                },
                                modifier = Modifier.weight(1f),
                            )
                            TextButton(onClick = { pushUndo(editState.copy(adjustments = ImageAdjustments())) }) { Text("0") }
                        }
                    }

                    EditorTab.DRAW -> {
                        val drawTools = listOf(
                            AnnotationTool.PEN, AnnotationTool.HIGHLIGHT, AnnotationTool.LINE,
                            AnnotationTool.ARROW, AnnotationTool.RECT, AnnotationTool.CIRCLE,
                            AnnotationTool.TEXT, AnnotationTool.ERASER,
                        )
                        LazyRow(horizontalArrangement = Arrangement.spacedBy(6.dp)) {
                            items(drawTools) { t ->
                                FilterChip(selected = activeTool == t, onClick = { activeTool = t }, label = { Text(t.label) })
                            }
                        }
                        Spacer(Modifier.height(6.dp))
                        Row(verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                            SWATCH_COLORS.forEach { c ->
                                Box(
                                    modifier = Modifier
                                        .size(26.dp)
                                        .clip(CircleShape)
                                        .background(c)
                                        .border(if (selectedColor == c) 2.5.dp else 1.dp, if (selectedColor == c) SnapAccent else Color.Gray, CircleShape)
                                        .clickable { selectedColor = c },
                                )
                            }
                            Slider(
                                value = if (activeTool == AnnotationTool.TEXT) textSizeRatio else strokeRatio,
                                onValueChange = { if (activeTool == AnnotationTool.TEXT) textSizeRatio = it else strokeRatio = it },
                                valueRange = if (activeTool == AnnotationTool.TEXT) 0.025f..0.09f else 0.004f..0.028f,
                                modifier = Modifier.weight(1f),
                            )
                        }
                    }

                    EditorTab.PRIVACY -> {
                        val privTools = listOf(AnnotationTool.BLUR, AnnotationTool.PIXELATE, AnnotationTool.REDACT, AnnotationTool.ERASER)
                        LazyRow(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                            items(privTools) { t ->
                                FilterChip(selected = activeTool == t, onClick = { activeTool = t }, label = { Text(t.label) })
                            }
                        }
                        if (activeTool == AnnotationTool.BLUR || activeTool == AnnotationTool.PIXELATE) {
                            Row(verticalAlignment = Alignment.CenterVertically) {
                                Text("Intensity", color = Color.LightGray, fontSize = 12.sp, modifier = Modifier.width(68.dp))
                                Slider(value = blurIntensity, onValueChange = { blurIntensity = it }, valueRange = 0.2f..1f, modifier = Modifier.weight(1f))
                            }
                        }
                        Text(
                            "Privacy masks are flattened permanently before sending.",
                            color = Color.Gray,
                            fontSize = 11.sp,
                        )
                    }
                }

                // Tab bar
                Row(modifier = Modifier.fillMaxWidth().padding(vertical = 6.dp), horizontalArrangement = Arrangement.SpaceEvenly) {
                    EditorTab.entries.forEach { tab ->
                        Text(
                            tab.label,
                            color = if (activeTab == tab) SnapAccent else Color.Gray,
                            fontWeight = if (activeTab == tab) FontWeight.Bold else FontWeight.Normal,
                            fontSize = 13.sp,
                            modifier = Modifier
                                .clip(RoundedCornerShape(8.dp))
                                .clickable {
                                    activeTab = tab
                                    if (tab == EditorTab.PRIVACY && activeTool !in listOf(AnnotationTool.BLUR, AnnotationTool.PIXELATE, AnnotationTool.REDACT)) {
                                        activeTool = AnnotationTool.REDACT
                                    } else if (tab == EditorTab.DRAW && activeTool in listOf(AnnotationTool.BLUR, AnnotationTool.PIXELATE, AnnotationTool.REDACT)) {
                                        activeTool = AnnotationTool.PEN
                                    }
                                }
                                .padding(horizontal = 12.dp, vertical = 6.dp),
                        )
                    }
                }

                // Bottom action row
                Row(modifier = Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.spacedBy(10.dp)) {
                    if (allowRetake && onRetake != null) {
                        OutlinedButton(onClick = onRetake, enabled = !sending, shape = RoundedCornerShape(12.dp)) {
                            Icon(Icons.Rounded.Refresh, contentDescription = null, modifier = Modifier.size(18.dp))
                            Spacer(Modifier.width(4.dp))
                            Text("Retake")
                        }
                    }
                    Button(
                        enabled = !sending && basePreviewBmp != null,
                        colors = ButtonDefaults.buttonColors(containerColor = SnapAccent),
                        shape = RoundedCornerShape(12.dp),
                        modifier = Modifier.weight(1f),
                        onClick = {
                            sending = true
                            sendError = null
                            scope.launch {
                                runCatching {
                                    val hasEdits = editState.hasEdits()
                                    val outFile = if (!hasEdits && originalFile != null && originalFile.exists()) {
                                        // Preserve original captured bytes untouched!
                                        originalFile
                                    } else {
                                        val fullBmp = DocumentProcessor.loadBitmap(context, sourceUri, 4096)
                                        val editedBmp = DocumentProcessor.renderFullEdits(fullBmp, editState)
                                        DocumentProcessor.saveBitmapJpeg(context, editedBmp, "edited", quality = 95)
                                    }
                                    outFile to hasEdits
                                }.onSuccess { (fileToSend, wasEdited) ->
                                    onSendFile(fileToSend, wasEdited) { ok, _ ->
                                        sending = false
                                        if (!ok) {
                                            sendError = "Transfer failed. Your photo is still here — tap Send to retry."
                                        }
                                    }
                                }.onFailure { exc ->
                                    sending = false
                                    sendError = "Export failed: ${exc.message}"
                                }
                            }
                        },
                    ) {
                        if (sending) {
                            CircularProgressIndicator(modifier = Modifier.size(18.dp), color = Color.White, strokeWidth = 2.dp)
                            Spacer(Modifier.width(8.dp))
                            Text("Sending...")
                        } else {
                            Icon(Icons.AutoMirrored.Rounded.Send, contentDescription = null, modifier = Modifier.size(18.dp))
                            Spacer(Modifier.width(8.dp))
                            Text(if (editState.hasEdits()) "Send Edited" else sendLabel)
                        }
                    }
                }
            }
        }
    }

    pendingTextPos?.let { pos ->
        AlertDialog(
            onDismissRequest = { pendingTextPos = null },
            title = { Text("Add Text") },
            text = { OutlinedTextField(value = textDraft, onValueChange = { textDraft = it }, placeholder = { Text("Enter text") }) },
            confirmButton = {
                Button(onClick = {
                    if (textDraft.isNotBlank()) {
                        pushUndo(
                            editState.copy(
                                annotations = editState.annotations + AnnotationElement.Label(
                                    text = textDraft,
                                    pos = pos,
                                    color = selectedColor.toArgb(),
                                    sizeRatio = textSizeRatio,
                                ),
                            ),
                        )
                    }
                    textDraft = ""
                    pendingTextPos = null
                }) { Text("Add") }
            },
            dismissButton = { TextButton(onClick = { pendingTextPos = null }) { Text("Cancel") } },
        )
    }
}
