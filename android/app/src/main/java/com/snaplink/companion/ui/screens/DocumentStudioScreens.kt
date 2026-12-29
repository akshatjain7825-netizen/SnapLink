package com.snaplink.companion.ui.screens

import android.graphics.Bitmap
import android.graphics.PointF
import android.graphics.RectF
import android.net.Uri
import androidx.compose.foundation.Canvas
import androidx.compose.foundation.Image
import androidx.compose.foundation.background
import androidx.compose.foundation.gestures.detectDragGestures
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
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.LazyRow
import androidx.compose.foundation.lazy.itemsIndexed
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.rounded.AddPhotoAlternate
import androidx.compose.material.icons.rounded.ArrowDownward
import androidx.compose.material.icons.rounded.ArrowUpward
import androidx.compose.material.icons.rounded.Close
import androidx.compose.material.icons.rounded.ContentCopy
import androidx.compose.material.icons.rounded.DeleteOutline
import androidx.compose.material.icons.rounded.Redo
import androidx.compose.material.icons.rounded.RotateRight
import androidx.compose.material.icons.rounded.Send
import androidx.compose.material.icons.rounded.Undo
import androidx.compose.material3.AlertDialog
import androidx.compose.material3.Button
import androidx.compose.material3.ButtonDefaults
import androidx.compose.material3.Card
import androidx.compose.material3.CircularProgressIndicator
import androidx.compose.material3.FilterChip
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.OutlinedButton
import androidx.compose.material3.OutlinedTextField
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
import androidx.compose.ui.unit.IntSize
import androidx.compose.ui.unit.dp
import com.snaplink.companion.document.AnnotationElement
import com.snaplink.companion.document.AnnotationTool
import com.snaplink.companion.document.DocumentProcessor
import com.snaplink.companion.document.PdfPageSize
import com.snaplink.companion.document.ScanFilter
import com.snaplink.companion.ui.theme.SnapAccent
import kotlinx.coroutines.launch
import java.io.File
import kotlin.math.hypot

@Composable
fun DocumentScannerScreen(
    sourceUri: Uri,
    onSendScan: (File) -> Unit,
    onAddToPdf: (Bitmap) -> Unit,
    onClose: () -> Unit,
) {
    val context = LocalContext.current
    val scope = rememberCoroutineScope()
    var srcBitmap by remember { mutableStateOf<Bitmap?>(null) }
    var previewBitmap by remember { mutableStateOf<Bitmap?>(null) }
    var filter by remember { mutableStateOf(ScanFilter.ENHANCED) }
    var rotation by remember { mutableFloatStateOf(0f) }
    var boxSize by remember { mutableStateOf(IntSize.Zero) }
    val corners = remember {
        mutableStateListOf<PointF>().apply { addAll(DocumentProcessor.defaultDocumentCorners()) }
    }
    var activeCorner by remember { mutableStateOf<Int?>(null) }

    LaunchedEffect(sourceUri) {
        srcBitmap = runCatching { DocumentProcessor.loadBitmap(context, sourceUri, 1800) }.getOrNull()
    }

    Surface(modifier = Modifier.fillMaxSize(), color = MaterialTheme.colorScheme.background) {
        Column(modifier = Modifier.fillMaxSize().statusBarsPadding().padding(14.dp)) {
            Row(
                modifier = Modifier.fillMaxWidth(),
                horizontalArrangement = Arrangement.SpaceBetween,
                verticalAlignment = Alignment.CenterVertically,
            ) {
                Text("Document Scanner", style = MaterialTheme.typography.titleLarge)
                IconButton(onClick = onClose) { Icon(Icons.Rounded.Close, contentDescription = "Close") }
            }

            Box(
                modifier = Modifier
                    .weight(1f)
                    .fillMaxWidth()
                    .background(Color.Black, RoundedCornerShape(14.dp))
                    .onSizeChanged { boxSize = it },
                contentAlignment = Alignment.Center,
            ) {
                val display = previewBitmap ?: srcBitmap
                if (display == null) {
                    CircularProgressIndicator(color = SnapAccent)
                } else {
                    Image(
                        bitmap = display.asImageBitmap(),
                        contentDescription = null,
                        contentScale = ContentScale.Fit,
                        modifier = Modifier.fillMaxSize(),
                    )
                    if (previewBitmap == null && boxSize.width > 0 && boxSize.height > 0) {
                        Canvas(
                            modifier = Modifier
                                .fillMaxSize()
                                .pointerInput(Unit) {
                                    detectDragGestures(
                                        onDragStart = { start ->
                                            val nx = (start.x / boxSize.width).coerceIn(0f, 1f)
                                            val ny = (start.y / boxSize.height).coerceIn(0f, 1f)
                                            activeCorner = corners.indices.minByOrNull { idx ->
                                                hypot(corners[idx].x - nx, corners[idx].y - ny)
                                            }
                                        },
                                        onDragEnd = { activeCorner = null },
                                        onDrag = { change, _ ->
                                            change.consume()
                                            val idx = activeCorner ?: return@detectDragGestures
                                            corners[idx] = PointF(
                                                (change.position.x / boxSize.width).coerceIn(0f, 1f),
                                                (change.position.y / boxSize.height).coerceIn(0f, 1f),
                                            )
                                        },
                                    )
                                },
                        ) {
                            val pts = corners.map { Offset(it.x * size.width, it.y * size.height) }
                            val path = Path().apply {
                                moveTo(pts[0].x, pts[0].y)
                                for (i in 1..3) lineTo(pts[i].x, pts[i].y)
                                close()
                            }
                            drawPath(path, color = SnapAccent, style = Stroke(width = 4f))
                            pts.forEach { p ->
                                drawCircle(color = SnapAccent, radius = 18f, center = p)
                                drawCircle(color = Color.White, radius = 10f, center = p)
                            }
                        }
                    }
                }
            }

            Spacer(Modifier.height(10.dp))
            LazyRow(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                itemsIndexed(ScanFilter.entries) { _, f ->
                    FilterChip(selected = filter == f, onClick = { filter = f }, label = { Text(f.label) })
                }
            }
            Spacer(Modifier.height(8.dp))
            Row(modifier = Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                IconButton(onClick = {
                    rotation = (rotation + 90f) % 360f
                    srcBitmap?.let { src ->
                        scope.launch {
                            previewBitmap = DocumentProcessor.perspectiveWarpAndFilter(src, corners.toList(), filter, rotation)
                        }
                    }
                }) { Icon(Icons.Rounded.RotateRight, contentDescription = "Rotate") }

                OutlinedButton(
                    modifier = Modifier.weight(1f),
                    onClick = {
                        val src = srcBitmap ?: return@OutlinedButton
                        scope.launch {
                            previewBitmap = if (previewBitmap == null) {
                                DocumentProcessor.perspectiveWarpAndFilter(src, corners.toList(), filter, rotation)
                            } else null
                        }
                    },
                ) { Text(if (previewBitmap == null) "Preview Scan" else "Adjust Corners") }

                Button(
                    modifier = Modifier.weight(1f),
                    colors = ButtonDefaults.buttonColors(containerColor = SnapAccent),
                    onClick = {
                        val src = srcBitmap ?: return@Button
                        scope.launch {
                            val finalBmp = previewBitmap
                                ?: DocumentProcessor.perspectiveWarpAndFilter(src, corners.toList(), filter, rotation)
                            val f = DocumentProcessor.saveBitmapJpeg(context, finalBmp, "scan", quality = 92)
                            onSendScan(f)
                            onClose()
                        }
                    },
                ) {
                    Icon(Icons.Rounded.Send, contentDescription = null, modifier = Modifier.size(16.dp))
                    Spacer(Modifier.width(6.dp))
                    Text("Send")
                }
            }
            TextButton(
                onClick = {
                    val src = srcBitmap ?: return@TextButton
                    scope.launch {
                        val finalBmp = previewBitmap
                            ?: DocumentProcessor.perspectiveWarpAndFilter(src, corners.toList(), filter, rotation)
                        onAddToPdf(finalBmp)
                        onClose()
                    }
                },
                modifier = Modifier.align(Alignment.CenterHorizontally),
            ) { Text("Add page to PDF Creator") }
        }
    }
}

@Composable
fun OfflineOcrDialog(
    sourceUri: Uri,
    onCopy: (String) -> Unit,
    onSendToLaptop: (String) -> Unit,
    onClose: () -> Unit,
) {
    val context = LocalContext.current
    var recognized by remember { mutableStateOf("") }
    var loading by remember { mutableStateOf(true) }
    var error by remember { mutableStateOf<String?>(null) }

    LaunchedEffect(sourceUri) {
        loading = true
        runCatching {
            val bmp = DocumentProcessor.loadBitmap(context, sourceUri, 2048)
            DocumentProcessor.recognizeTextOffline(bmp)
        }.onSuccess {
            recognized = it
            loading = false
        }.onFailure {
            error = it.message ?: "OCR failed."
            loading = false
        }
    }

    AlertDialog(
        onDismissRequest = onClose,
        title = { Text("Offline OCR Result") },
        text = {
            Column(verticalArrangement = Arrangement.spacedBy(8.dp)) {
                if (loading) {
                    Row(verticalAlignment = Alignment.CenterVertically) {
                        CircularProgressIndicator(modifier = Modifier.size(20.dp))
                        Spacer(Modifier.width(10.dp))
                        Text("Recognizing text on-device...")
                    }
                } else if (error != null) {
                    Text(error.orEmpty(), color = MaterialTheme.colorScheme.error)
                } else {
                    OutlinedTextField(
                        value = recognized,
                        onValueChange = { recognized = it },
                        placeholder = { Text("No text detected") },
                        minLines = 6,
                        maxLines = 12,
                        modifier = Modifier.fillMaxWidth(),
                    )
                }
            }
        },
        confirmButton = {
            Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                TextButton(
                    enabled = recognized.isNotBlank(),
                    onClick = { onCopy(recognized) },
                ) {
                    Icon(Icons.Rounded.ContentCopy, contentDescription = null, modifier = Modifier.size(16.dp))
                    Text(" Copy")
                }
                Button(
                    enabled = recognized.isNotBlank(),
                    onClick = {
                        onSendToLaptop(recognized)
                        onClose()
                    },
                ) { Text("Send") }
            }
        },
        dismissButton = { TextButton(onClick = onClose) { Text("Close") } },
    )
}

@Composable
fun PdfCreatorScreen(
    pages: List<Pair<Bitmap, Float>>,
    onPickMoreImages: () -> Unit,
    onUpdatePages: (List<Pair<Bitmap, Float>>) -> Unit,
    onSendPdf: (File) -> Unit,
    onClose: () -> Unit,
) {
    val context = LocalContext.current
    val scope = rememberCoroutineScope()
    var pageSize by remember { mutableStateOf(PdfPageSize.A4) }
    var generating by remember { mutableStateOf(false) }

    Surface(modifier = Modifier.fillMaxSize(), color = MaterialTheme.colorScheme.background) {
        Column(modifier = Modifier.fillMaxSize().statusBarsPadding().padding(14.dp)) {
            Row(
                modifier = Modifier.fillMaxWidth(),
                horizontalArrangement = Arrangement.SpaceBetween,
                verticalAlignment = Alignment.CenterVertically,
            ) {
                Text("PDF Creator (${pages.size} pages)", style = MaterialTheme.typography.titleLarge)
                IconButton(onClick = onClose) { Icon(Icons.Rounded.Close, contentDescription = "Close") }
            }

            LazyRow(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                itemsIndexed(PdfPageSize.entries) { _, sz ->
                    FilterChip(selected = pageSize == sz, onClick = { pageSize = sz }, label = { Text(sz.label) })
                }
            }

            Spacer(Modifier.height(10.dp))
            LazyColumn(modifier = Modifier.weight(1f), verticalArrangement = Arrangement.spacedBy(10.dp)) {
                itemsIndexed(pages) { index, (bmp, rot) ->
                    Card(modifier = Modifier.fillMaxWidth()) {
                        Row(
                            modifier = Modifier.fillMaxWidth().padding(10.dp),
                            verticalAlignment = Alignment.CenterVertically,
                        ) {
                            Image(
                                bitmap = bmp.asImageBitmap(),
                                contentDescription = "Page ${index + 1}",
                                modifier = Modifier.size(64.dp),
                                contentScale = ContentScale.Crop,
                            )
                            Spacer(Modifier.width(12.dp))
                            Text("Page ${index + 1} (${rot.toInt()}°)", modifier = Modifier.weight(1f))
                            IconButton(
                                enabled = index > 0,
                                onClick = {
                                    val copy = pages.toMutableList()
                                    val item = copy.removeAt(index)
                                    copy.add(index - 1, item)
                                    onUpdatePages(copy)
                                },
                            ) { Icon(Icons.Rounded.ArrowUpward, contentDescription = "Move up") }
                            IconButton(
                                enabled = index < pages.lastIndex,
                                onClick = {
                                    val copy = pages.toMutableList()
                                    val item = copy.removeAt(index)
                                    copy.add(index + 1, item)
                                    onUpdatePages(copy)
                                },
                            ) { Icon(Icons.Rounded.ArrowDownward, contentDescription = "Move down") }
                            IconButton(onClick = {
                                val copy = pages.toMutableList()
                                copy[index] = bmp to ((rot + 90f) % 360f)
                                onUpdatePages(copy)
                            }) { Icon(Icons.Rounded.RotateRight, contentDescription = "Rotate") }
                            IconButton(onClick = {
                                val copy = pages.toMutableList()
                                copy.removeAt(index)
                                onUpdatePages(copy)
                            }) { Icon(Icons.Rounded.DeleteOutline, contentDescription = "Remove") }
                        }
                    }
                }
            }

            Spacer(Modifier.height(10.dp))
            Row(modifier = Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.spacedBy(10.dp)) {
                OutlinedButton(onClick = onPickMoreImages, modifier = Modifier.weight(1f)) {
                    Icon(Icons.Rounded.AddPhotoAlternate, contentDescription = null, modifier = Modifier.size(18.dp))
                    Spacer(Modifier.width(6.dp))
                    Text("Add Images")
                }
                Button(
                    enabled = pages.isNotEmpty() && !generating,
                    colors = ButtonDefaults.buttonColors(containerColor = SnapAccent),
                    modifier = Modifier.weight(1f),
                    onClick = {
                        generating = true
                        scope.launch {
                            val pdf = DocumentProcessor.buildPdf(context, pages, pageSize)
                            generating = false
                            onSendPdf(pdf)
                            onClose()
                        }
                    },
                ) {
                    Text(if (generating) "Building..." else "Export & Send")
                }
            }
        }
    }
}

@Composable
fun ImageAnnotatorScreen(
    sourceUri: Uri,
    onSendFlattened: (File) -> Unit,
    onClose: () -> Unit,
) {
    val context = LocalContext.current
    val scope = rememberCoroutineScope()
    var baseBmp by remember { mutableStateOf<Bitmap?>(null) }
    var activeTool by remember { mutableStateOf(AnnotationTool.PEN) }
    var boxSize by remember { mutableStateOf(IntSize.Zero) }
    val elements = remember { mutableStateListOf<AnnotationElement>() }
    val redoStack = remember { mutableStateListOf<AnnotationElement>() }
    var pendingText by remember { mutableStateOf<PointF?>(null) }
    var labelInput by remember { mutableStateOf("") }

    var livePoints by remember { mutableStateOf<List<PointF>>(emptyList()) }
    var dragStart by remember { mutableStateOf<PointF?>(null) }
    var dragEnd by remember { mutableStateOf<PointF?>(null) }

    LaunchedEffect(sourceUri) {
        baseBmp = runCatching { DocumentProcessor.loadBitmap(context, sourceUri, 1800) }.getOrNull()
    }

    Surface(modifier = Modifier.fillMaxSize(), color = MaterialTheme.colorScheme.background) {
        Column(modifier = Modifier.fillMaxSize().statusBarsPadding().padding(14.dp)) {
            Row(
                modifier = Modifier.fillMaxWidth(),
                horizontalArrangement = Arrangement.SpaceBetween,
                verticalAlignment = Alignment.CenterVertically,
            ) {
                Text("Annotate & Redact", style = MaterialTheme.typography.titleLarge)
                Row {
                    IconButton(
                        enabled = elements.isNotEmpty(),
                        onClick = { redoStack.add(elements.removeAt(elements.lastIndex)) },
                    ) { Icon(Icons.Rounded.Undo, contentDescription = "Undo") }
                    IconButton(
                        enabled = redoStack.isNotEmpty(),
                        onClick = { elements.add(redoStack.removeAt(redoStack.lastIndex)) },
                    ) { Icon(Icons.Rounded.Redo, contentDescription = "Redo") }
                    IconButton(onClick = onClose) { Icon(Icons.Rounded.Close, contentDescription = "Close") }
                }
            }

            Box(
                modifier = Modifier
                    .weight(1f)
                    .fillMaxWidth()
                    .background(Color.Black, RoundedCornerShape(14.dp))
                    .onSizeChanged { boxSize = it },
                contentAlignment = Alignment.Center,
            ) {
                val bmp = baseBmp
                if (bmp == null) {
                    CircularProgressIndicator(color = SnapAccent)
                } else {
                    Image(
                        bitmap = bmp.asImageBitmap(),
                        contentDescription = null,
                        contentScale = ContentScale.FillBounds,
                        modifier = Modifier.fillMaxSize(),
                    )
                    Canvas(
                        modifier = Modifier
                            .fillMaxSize()
                            .pointerInput(activeTool) {
                                detectDragGestures(
                                    onDragStart = { start ->
                                        val p = PointF((start.x / boxSize.width).coerceIn(0f, 1f), (start.y / boxSize.height).coerceIn(0f, 1f))
                                        if (activeTool == AnnotationTool.TEXT) {
                                            pendingText = p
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
                                        when (activeTool) {
                                            AnnotationTool.PEN -> if (livePoints.size > 1) {
                                                elements.add(AnnotationElement.Stroke(livePoints, SnapAccent.toArgb(), 0.01f, false))
                                                redoStack.clear()
                                            }
                                            AnnotationTool.HIGHLIGHT -> if (livePoints.size > 1) {
                                                elements.add(AnnotationElement.Stroke(livePoints, Color.Yellow.toArgb(), 0.032f, true))
                                                redoStack.clear()
                                            }
                                            AnnotationTool.RECT -> if (s != null && e != null) {
                                                elements.add(AnnotationElement.Box(RectF(minOf(s.x, e.x), minOf(s.y, e.y), maxOf(s.x, e.x), maxOf(s.y, e.y)), Color.Red.toArgb()))
                                                redoStack.clear()
                                            }
                                            AnnotationTool.BLUR -> if (s != null && e != null) {
                                                elements.add(AnnotationElement.BlurRedaction(RectF(minOf(s.x, e.x), minOf(s.y, e.y), maxOf(s.x, e.x), maxOf(s.y, e.y))))
                                                redoStack.clear()
                                            }
                                            AnnotationTool.TEXT -> Unit
                                        }
                                        livePoints = emptyList()
                                        dragStart = null
                                        dragEnd = null
                                    },
                                )
                            },
                    ) {
                        for (el in elements) {
                            when (el) {
                                is AnnotationElement.Stroke -> if (el.points.size > 1) {
                                    val path = Path().apply {
                                        moveTo(el.points[0].x * size.width, el.points[0].y * size.height)
                                        for (i in 1 until el.points.size) lineTo(el.points[i].x * size.width, el.points[i].y * size.height)
                                    }
                                    drawPath(
                                        path,
                                        color = Color(el.color).copy(alpha = if (el.isHighlight) 0.42f else 1f),
                                        style = Stroke(width = (el.widthRatio * size.width).coerceAtLeast(5f)),
                                    )
                                }
                                is AnnotationElement.Box -> drawRect(
                                    color = Color(el.color),
                                    topLeft = Offset(el.rect.left * size.width, el.rect.top * size.height),
                                    size = Size((el.rect.width()) * size.width, (el.rect.height()) * size.height),
                                    style = Stroke(width = 5f),
                                )
                                is AnnotationElement.BlurRedaction -> drawRect(
                                    color = Color(0xCC27272A),
                                    topLeft = Offset(el.rect.left * size.width, el.rect.top * size.height),
                                    size = Size(el.rect.width() * size.width, el.rect.height() * size.height),
                                )
                                is AnnotationElement.Label -> Unit
                            }
                        }
                        if (livePoints.size > 1) {
                            val path = Path().apply {
                                moveTo(livePoints[0].x * size.width, livePoints[0].y * size.height)
                                for (i in 1 until livePoints.size) lineTo(livePoints[i].x * size.width, livePoints[i].y * size.height)
                            }
                            drawPath(path, color = SnapAccent, style = Stroke(width = 7f))
                        }
                    }
                }
            }

            Spacer(Modifier.height(10.dp))
            LazyRow(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                itemsIndexed(AnnotationTool.entries) { _, t ->
                    FilterChip(selected = activeTool == t, onClick = { activeTool = t }, label = { Text(t.label) })
                }
            }
            Spacer(Modifier.height(8.dp))
            Button(
                modifier = Modifier.fillMaxWidth(),
                colors = ButtonDefaults.buttonColors(containerColor = SnapAccent),
                onClick = {
                    val bmp = baseBmp ?: return@Button
                    scope.launch {
                        val flattened = DocumentProcessor.renderFlattenedAnnotations(bmp, elements.toList())
                        val out = DocumentProcessor.saveBitmapJpeg(context, flattened, "annotated", quality = 94)
                        onSendFlattened(out)
                        onClose()
                    }
                },
            ) { Text("Flatten & Send (Original Preserved)") }
        }
    }

    pendingText?.let { pos ->
        AlertDialog(
            onDismissRequest = { pendingText = null },
            title = { Text("Add Text Label") },
            text = { OutlinedTextField(value = labelInput, onValueChange = { labelInput = it }, placeholder = { Text("Label text") }) },
            confirmButton = {
                Button(onClick = {
                    if (labelInput.isNotBlank()) {
                        elements.add(AnnotationElement.Label(labelInput, pos, Color.White.toArgb()))
                        redoStack.clear()
                    }
                    labelInput = ""
                    pendingText = null
                }) { Text("Add") }
            },
            dismissButton = { TextButton(onClick = { pendingText = null }) { Text("Cancel") } },
        )
    }
}
