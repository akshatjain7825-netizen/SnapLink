package com.snaplink.companion.ui.screens

import android.content.Intent
import android.graphics.Bitmap
import android.graphics.PointF
import android.net.Uri
import androidx.activity.compose.BackHandler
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
import androidx.compose.foundation.layout.navigationBarsPadding
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.statusBarsPadding
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.LazyRow
import androidx.compose.foundation.lazy.itemsIndexed
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.automirrored.rounded.RotateRight
import androidx.compose.material.icons.automirrored.rounded.Send
import androidx.compose.material.icons.rounded.AddPhotoAlternate
import androidx.compose.material.icons.rounded.ArrowDownward
import androidx.compose.material.icons.rounded.ArrowUpward
import androidx.compose.material.icons.rounded.Close
import androidx.compose.material.icons.rounded.ContentCopy
import androidx.compose.material.icons.rounded.DeleteOutline
import androidx.compose.material.icons.rounded.DocumentScanner
import androidx.compose.material.icons.rounded.Share
import androidx.compose.material.icons.rounded.TextSnippet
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
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.Path
import androidx.compose.ui.graphics.asImageBitmap
import androidx.compose.ui.graphics.drawscope.Stroke
import androidx.compose.ui.input.pointer.pointerInput
import androidx.compose.ui.layout.ContentScale
import androidx.compose.ui.layout.onSizeChanged
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.unit.IntSize
import androidx.compose.ui.unit.dp
import androidx.core.content.FileProvider
import com.snaplink.companion.document.DocumentProcessor
import com.snaplink.companion.document.ImageViewportMapper
import com.snaplink.companion.document.PdfPageSize
import com.snaplink.companion.document.ScanFilter
import com.snaplink.companion.ui.theme.SnapAccent
import kotlinx.coroutines.launch
import java.io.File
import kotlin.math.hypot

@Composable
fun DocumentScannerScreen(
    sourceUri: Uri,
    forPdfMode: Boolean = false,
    onRetake: (() -> Unit)? = null,
    onSendScan: (File) -> Unit,
    onAddToPdf: (Bitmap) -> Unit,
    onRunOcr: (Uri) -> Unit = {},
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

    BackHandler { onClose() }

    LaunchedEffect(sourceUri) {
        srcBitmap = runCatching { DocumentProcessor.loadBitmap(context, sourceUri, 1800) }.getOrNull()
    }

    Surface(modifier = Modifier.fillMaxSize(), color = MaterialTheme.colorScheme.background) {
        Column(modifier = Modifier.fillMaxSize().statusBarsPadding().navigationBarsPadding().padding(14.dp)) {
            Row(
                modifier = Modifier.fillMaxWidth(),
                horizontalArrangement = Arrangement.SpaceBetween,
                verticalAlignment = Alignment.CenterVertically,
            ) {
                Text(if (forPdfMode) "Adjust PDF Page" else "Document Scanner", style = MaterialTheme.typography.titleLarge)
                IconButton(onClick = onClose) { Icon(Icons.Rounded.Close, contentDescription = "Close") }
            }
            if (previewBitmap == null) {
                Text(
                    "Manual corner adjustment — drag handles to outline your document.",
                    style = MaterialTheme.typography.bodySmall,
                    color = MaterialTheme.colorScheme.onSurfaceVariant,
                    modifier = Modifier.padding(bottom = 6.dp),
                )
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
                    val bounds = ImageViewportMapper.computeFitBounds(
                        boxSize.width.toFloat(),
                        boxSize.height.toFloat(),
                        display.width.toFloat(),
                        display.height.toFloat(),
                    )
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
                                .pointerInput(bounds) {
                                    detectDragGestures(
                                        onDragStart = { start ->
                                            val (u, v) = ImageViewportMapper.screenToNormalizedImage(start.x, start.y, bounds)
                                            activeCorner = corners.indices.minByOrNull { idx ->
                                                hypot(corners[idx].x - u, corners[idx].y - v)
                                            }
                                        },
                                        onDragEnd = { activeCorner = null },
                                        onDrag = { change, _ ->
                                            change.consume()
                                            val idx = activeCorner ?: return@detectDragGestures
                                            val (u, v) = ImageViewportMapper.screenToNormalizedImage(change.position.x, change.position.y, bounds)
                                            corners[idx] = PointF(u, v)
                                        },
                                    )
                                },
                        ) {
                            val pts = corners.map {
                                val (sx, sy) = ImageViewportMapper.normalizedImageToScreen(it.x, it.y, bounds)
                                Offset(sx, sy)
                            }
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
                    FilterChip(
                        selected = filter == f,
                        onClick = {
                            filter = f
                            if (previewBitmap != null) {
                                srcBitmap?.let { src ->
                                    scope.launch {
                                        previewBitmap = DocumentProcessor.perspectiveWarpAndFilter(src, corners.toList(), f, rotation)
                                    }
                                }
                            }
                        },
                        label = { Text(f.label) },
                    )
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
                }) { Icon(Icons.AutoMirrored.Rounded.RotateRight, contentDescription = "Rotate") }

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
                ) { Text(if (previewBitmap == null) "Preview" else "Corners") }

                if (forPdfMode) {
                    Button(
                        modifier = Modifier.weight(1f),
                        colors = ButtonDefaults.buttonColors(containerColor = SnapAccent),
                        onClick = {
                            val src = srcBitmap ?: return@Button
                            scope.launch {
                                val finalBmp = previewBitmap
                                    ?: DocumentProcessor.perspectiveWarpAndFilter(src, corners.toList(), filter, rotation)
                                onAddToPdf(finalBmp)
                            }
                        },
                    ) { Text("Add to PDF") }
                } else {
                    Button(
                        modifier = Modifier.weight(1f),
                        colors = ButtonDefaults.buttonColors(containerColor = SnapAccent),
                        onClick = {
                            val src = srcBitmap ?: return@Button
                            scope.launch {
                                val finalBmp = previewBitmap
                                    ?: DocumentProcessor.perspectiveWarpAndFilter(src, corners.toList(), filter, rotation)
                                val f = DocumentProcessor.saveBitmapJpeg(context, finalBmp, "scan", quality = 94)
                                onSendScan(f)
                                onClose()
                            }
                        },
                    ) {
                        Icon(Icons.AutoMirrored.Rounded.Send, contentDescription = null, modifier = Modifier.size(16.dp))
                        Spacer(Modifier.width(6.dp))
                        Text("Send")
                    }
                }
            }
            if (!forPdfMode) {
                Row(
                    modifier = Modifier.fillMaxWidth(),
                    horizontalArrangement = Arrangement.SpaceEvenly,
                ) {
                    if (onRetake != null) {
                        TextButton(onClick = onRetake) { Text("Retake") }
                    }
                    TextButton(onClick = {
                        val src = srcBitmap ?: return@TextButton
                        scope.launch {
                            val finalBmp = previewBitmap
                                ?: DocumentProcessor.perspectiveWarpAndFilter(src, corners.toList(), filter, rotation)
                            val f = DocumentProcessor.saveBitmapJpeg(context, finalBmp, "scan_ocr", quality = 94)
                            onRunOcr(Uri.fromFile(f))
                        }
                    }) {
                        Icon(Icons.Rounded.TextSnippet, contentDescription = null, modifier = Modifier.size(16.dp))
                        Text(" OCR")
                    }
                    TextButton(onClick = {
                        val src = srcBitmap ?: return@TextButton
                        scope.launch {
                            val finalBmp = previewBitmap
                                ?: DocumentProcessor.perspectiveWarpAndFilter(src, corners.toList(), filter, rotation)
                            onAddToPdf(finalBmp)
                        }
                    }) { Text("Add to PDF") }
                }
            }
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
                TextButton(enabled = recognized.isNotBlank(), onClick = { onCopy(recognized) }) {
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
    onScanDocumentPage: () -> Unit,
    onPickMoreImages: () -> Unit,
    onUpdatePages: (List<Pair<Bitmap, Float>>) -> Unit,
    onSendPdf: (File) -> Unit,
    onClose: () -> Unit,
) {
    val context = LocalContext.current
    val scope = rememberCoroutineScope()
    var pageSize by remember { mutableStateOf(PdfPageSize.A4) }
    var landscape by remember { mutableStateOf(false) }
    var fileName by remember { mutableStateOf("SnapLink_Document") }
    var generating by remember { mutableStateOf(false) }
    var showDiscard by remember { mutableStateOf(false) }

    fun requestBack() {
        if (pages.isNotEmpty()) showDiscard = true else onClose()
    }

    BackHandler { requestBack() }

    Surface(modifier = Modifier.fillMaxSize(), color = MaterialTheme.colorScheme.background) {
        Column(modifier = Modifier.fillMaxSize().statusBarsPadding().navigationBarsPadding().padding(14.dp)) {
            Row(
                modifier = Modifier.fillMaxWidth(),
                horizontalArrangement = Arrangement.SpaceBetween,
                verticalAlignment = Alignment.CenterVertically,
            ) {
                Text("PDF Creator (${pages.size} pages)", style = MaterialTheme.typography.titleLarge)
                IconButton(onClick = { requestBack() }) { Icon(Icons.Rounded.Close, contentDescription = "Close") }
            }

            OutlinedTextField(
                value = fileName,
                onValueChange = { fileName = it },
                label = { Text("PDF filename") },
                singleLine = true,
                modifier = Modifier.fillMaxWidth(),
            )
            Spacer(Modifier.height(8.dp))

            LazyRow(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                itemsIndexed(PdfPageSize.entries) { _, sz ->
                    FilterChip(selected = pageSize == sz, onClick = { pageSize = sz }, label = { Text(sz.label) })
                }
                if (pageSize != PdfPageSize.FIT) {
                    item {
                        FilterChip(
                            selected = landscape,
                            onClick = { landscape = !landscape },
                            label = { Text(if (landscape) "Landscape" else "Portrait") },
                        )
                    }
                }
            }

            Spacer(Modifier.height(10.dp))
            Row(modifier = Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.spacedBy(10.dp)) {
                Button(
                    onClick = onScanDocumentPage,
                    colors = ButtonDefaults.buttonColors(containerColor = SnapAccent),
                    modifier = Modifier.weight(1f),
                ) {
                    Icon(Icons.Rounded.DocumentScanner, contentDescription = null, modifier = Modifier.size(18.dp))
                    Spacer(Modifier.width(6.dp))
                    Text("Scan Document")
                }
                OutlinedButton(onClick = onPickMoreImages, modifier = Modifier.weight(1f)) {
                    Icon(Icons.Rounded.AddPhotoAlternate, contentDescription = null, modifier = Modifier.size(18.dp))
                    Spacer(Modifier.width(6.dp))
                    Text("Gallery")
                }
            }

            Spacer(Modifier.height(10.dp))
            if (pages.isEmpty()) {
                Box(modifier = Modifier.weight(1f).fillMaxWidth(), contentAlignment = Alignment.Center) {
                    Text(
                        "Scan documents with the live camera or import images from your gallery.",
                        style = MaterialTheme.typography.bodySmall,
                        color = MaterialTheme.colorScheme.onSurfaceVariant,
                    )
                }
            } else {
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
                                }) { Icon(Icons.AutoMirrored.Rounded.RotateRight, contentDescription = "Rotate") }
                                IconButton(onClick = {
                                    val copy = pages.toMutableList()
                                    copy.removeAt(index)
                                    onUpdatePages(copy)
                                }) { Icon(Icons.Rounded.DeleteOutline, contentDescription = "Remove") }
                            }
                        }
                    }
                }
            }

            Spacer(Modifier.height(10.dp))
            Row(modifier = Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.spacedBy(10.dp)) {
                OutlinedButton(
                    enabled = pages.isNotEmpty() && !generating,
                    modifier = Modifier.weight(1f),
                    onClick = {
                        generating = true
                        scope.launch {
                            val pdf = DocumentProcessor.buildPdf(context, pages, pageSize, outputName = fileName, landscape = landscape)
                            generating = false
                            val uri = FileProvider.getUriForFile(context, "${context.packageName}.fileprovider", pdf)
                            val share = Intent(Intent.ACTION_SEND).apply {
                                type = "application/pdf"
                                putExtra(Intent.EXTRA_STREAM, uri)
                                addFlags(Intent.FLAG_GRANT_READ_URI_PERMISSION)
                            }
                            runCatching { context.startActivity(Intent.createChooser(share, "Share PDF")) }
                        }
                    },
                ) {
                    Icon(Icons.Rounded.Share, contentDescription = null, modifier = Modifier.size(16.dp))
                    Spacer(Modifier.width(4.dp))
                    Text("Share")
                }
                Button(
                    enabled = pages.isNotEmpty() && !generating,
                    colors = ButtonDefaults.buttonColors(containerColor = SnapAccent),
                    modifier = Modifier.weight(1f),
                    onClick = {
                        generating = true
                        scope.launch {
                            val pdf = DocumentProcessor.buildPdf(context, pages, pageSize, outputName = fileName, landscape = landscape)
                            generating = false
                            onSendPdf(pdf)
                            onClose()
                        }
                    },
                ) {
                    Text(if (generating) "Building..." else "Send to Laptop")
                }
            }
        }
    }

    if (showDiscard) {
        AlertDialog(
            onDismissRequest = { showDiscard = false },
            title = { Text("Discard PDF session?") },
            text = { Text("You have ${pages.size} page(s) in this PDF draft.") },
            confirmButton = {
                Button(onClick = {
                    showDiscard = false
                    onClose()
                }) { Text("Discard") }
            },
            dismissButton = {
                TextButton(onClick = { showDiscard = false }) { Text("Keep Editing") }
            },
        )
    }
}
