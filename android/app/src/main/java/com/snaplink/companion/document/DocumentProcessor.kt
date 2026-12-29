package com.snaplink.companion.document

import android.content.Context
import android.graphics.Bitmap
import android.graphics.BitmapFactory
import android.graphics.Canvas
import android.graphics.Color
import android.graphics.ColorMatrix
import android.graphics.ColorMatrixColorFilter
import android.graphics.Matrix
import android.graphics.Paint
import android.graphics.Path
import android.graphics.PointF
import android.graphics.Rect
import android.graphics.RectF
import android.graphics.pdf.PdfDocument
import android.net.Uri
import androidx.exifinterface.media.ExifInterface
import com.google.mlkit.vision.common.InputImage
import com.google.mlkit.vision.text.TextRecognition
import com.google.mlkit.vision.text.latin.TextRecognizerOptions
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.suspendCancellableCoroutine
import kotlinx.coroutines.withContext
import java.io.File
import java.io.FileOutputStream
import kotlin.coroutines.resume
import kotlin.coroutines.resumeWithException
import kotlin.math.hypot
import kotlin.math.roundToInt

enum class ScanFilter(val label: String) {
    COLOR("Original"),
    ENHANCED("Enhanced"),
    GRAYSCALE("Grayscale"),
    BW("Black & White"),
}

enum class PdfPageSize(val label: String, val widthPt: Int, val heightPt: Int) {
    A4("A4", 595, 842),
    LETTER("Letter", 612, 792),
    FIT("Fit Image", 0, 0),
}

enum class AnnotationTool(val label: String) {
    PEN("Draw"),
    HIGHLIGHT("Highlight"),
    RECT("Box"),
    BLUR("Blur"),
    TEXT("Text"),
}

sealed interface AnnotationElement {
    data class Stroke(val points: List<PointF>, val color: Int, val widthRatio: Float, val isHighlight: Boolean) : AnnotationElement
    data class Box(val rect: RectF, val color: Int) : AnnotationElement
    data class BlurRedaction(val rect: RectF) : AnnotationElement
    data class Label(val text: String, val pos: PointF, val color: Int) : AnnotationElement
}

object DocumentProcessor {
    private val textRecognizer by lazy {
        TextRecognition.getClient(TextRecognizerOptions.DEFAULT_OPTIONS)
    }

    /**
     * Load a scaled bitmap honoring EXIF orientation (never modifies the original file).
     */
    fun loadBitmap(context: Context, uri: Uri, maxDim: Int = 2048): Bitmap {
        val boundsOpts = BitmapFactory.Options().apply { inJustDecodeBounds = true }
        context.contentResolver.openInputStream(uri)?.use {
            BitmapFactory.decodeStream(it, null, boundsOpts)
        }
        var sample = 1
        while (maxOf(boundsOpts.outWidth, boundsOpts.outHeight) / sample > maxDim) {
            sample *= 2
        }
        val decodeOpts = BitmapFactory.Options().apply { inSampleSize = sample }
        val raw = context.contentResolver.openInputStream(uri)?.use {
            BitmapFactory.decodeStream(it, null, decodeOpts)
        } ?: error("Cannot decode image.")

        val rotation = runCatching {
            context.contentResolver.openInputStream(uri)?.use { inp ->
                when (ExifInterface(inp).getAttributeInt(ExifInterface.TAG_ORIENTATION, ExifInterface.ORIENTATION_NORMAL)) {
                    ExifInterface.ORIENTATION_ROTATE_90 -> 90f
                    ExifInterface.ORIENTATION_ROTATE_180 -> 180f
                    ExifInterface.ORIENTATION_ROTATE_270 -> 270f
                    else -> 0f
                }
            } ?: 0f
        }.getOrDefault(0f)

        return if (rotation != 0f) rotateBitmap(raw, rotation) else raw
    }

    fun rotateBitmap(src: Bitmap, degrees: Float): Bitmap {
        val m = Matrix().apply { postRotate(degrees) }
        return Bitmap.createBitmap(src, 0, 0, src.width, src.height, m, true)
    }

    /**
     * Simple default 4-corner quad inset (top-left, top-right, bottom-right, bottom-left) in 0..1 space.
     */
    fun defaultDocumentCorners(): List<PointF> = listOf(
        PointF(0.08f, 0.08f),
        PointF(0.92f, 0.08f),
        PointF(0.92f, 0.92f),
        PointF(0.08f, 0.92f),
    )

    /**
     * Perspective warp + scan filter applied locally using Android Matrix.setPolyToPoly.
     */
    suspend fun perspectiveWarpAndFilter(
        src: Bitmap,
        normalizedCorners: List<PointF>,
        filter: ScanFilter,
        rotationDegrees: Float = 0f,
    ): Bitmap = withContext(Dispatchers.Default) {
        val pts = normalizedCorners.map { PointF(it.x * src.width, it.y * src.height) }
        val topW = hypot((pts[1].x - pts[0].x).toDouble(), (pts[1].y - pts[0].y).toDouble())
        val botW = hypot((pts[2].x - pts[3].x).toDouble(), (pts[2].y - pts[3].y).toDouble())
        val leftH = hypot((pts[3].x - pts[0].x).toDouble(), (pts[3].y - pts[0].y).toDouble())
        val rightH = hypot((pts[2].x - pts[1].x).toDouble(), (pts[2].y - pts[1].y).toDouble())

        val outW = maxOf(topW, botW).roundToInt().coerceIn(300, 2400)
        val outH = maxOf(leftH, rightH).roundToInt().coerceIn(300, 3200)

        val srcArr = floatArrayOf(
            pts[0].x, pts[0].y,
            pts[1].x, pts[1].y,
            pts[2].x, pts[2].y,
            pts[3].x, pts[3].y,
        )
        val dstArr = floatArrayOf(
            0f, 0f,
            outW.toFloat(), 0f,
            outW.toFloat(), outH.toFloat(),
            0f, outH.toFloat(),
        )
        val matrix = Matrix()
        matrix.setPolyToPoly(srcArr, 0, dstArr, 0, 4)

        val out = Bitmap.createBitmap(outW, outH, Bitmap.Config.ARGB_8888)
        val canvas = Canvas(out)
        val paint = Paint(Paint.ANTI_ALIAS_FLAG or Paint.FILTER_BITMAP_FLAG)
        paint.colorFilter = when (filter) {
            ScanFilter.COLOR -> null
            ScanFilter.ENHANCED -> ColorMatrixColorFilter(
                ColorMatrix(
                    floatArrayOf(
                        1.25f, 0f, 0f, 0f, -15f,
                        0f, 1.25f, 0f, 0f, -15f,
                        0f, 0f, 1.25f, 0f, -15f,
                        0f, 0f, 0f, 1f, 0f,
                    ),
                ),
            )
            ScanFilter.GRAYSCALE -> ColorMatrixColorFilter(ColorMatrix().apply { setSaturation(0f) })
            ScanFilter.BW -> {
                val cm = ColorMatrix().apply { setSaturation(0f) }
                cm.postConcat(
                    ColorMatrix(
                        floatArrayOf(
                            2.1f, 0f, 0f, 0f, -150f,
                            0f, 2.1f, 0f, 0f, -150f,
                            0f, 0f, 2.1f, 0f, -150f,
                            0f, 0f, 0f, 1f, 0f,
                        ),
                    ),
                )
                ColorMatrixColorFilter(cm)
            }
        }
        canvas.drawBitmap(src, matrix, paint)
        if (rotationDegrees != 0f) rotateBitmap(out, rotationDegrees) else out
    }

    /**
     * Offline on-device English OCR powered by bundled ML Kit Text Recognition (no internet required).
     */
    suspend fun recognizeTextOffline(bitmap: Bitmap): String = suspendCancellableCoroutine { cont ->
        val image = InputImage.fromBitmap(bitmap, 0)
        textRecognizer.process(image)
            .addOnSuccessListener { result ->
                if (cont.isActive) cont.resume(result.text.trim())
            }
            .addOnFailureListener { exc ->
                if (cont.isActive) cont.resumeWithException(exc)
            }
    }

    /**
     * Generate a multi-page PDF locally using Android's PdfDocument (no cloud APIs).
     */
    suspend fun buildPdf(
        context: Context,
        pages: List<Pair<Bitmap, Float>>,
        pageSize: PdfPageSize,
        outputName: String = "SnapLink_Scan_${System.currentTimeMillis()}.pdf",
    ): File = withContext(Dispatchers.IO) {
        require(pages.isNotEmpty()) { "Add at least one page to create a PDF." }
        val doc = PdfDocument()
        try {
            pages.forEachIndexed { idx, (rawBmp, rot) ->
                val bmp = if (rot != 0f) rotateBitmap(rawBmp, rot) else rawBmp
                val pageW = if (pageSize == PdfPageSize.FIT) bmp.width.coerceAtMost(1800) else pageSize.widthPt
                val pageH = if (pageSize == PdfPageSize.FIT) bmp.height.coerceAtMost(2400) else pageSize.heightPt
                val info = PdfDocument.PageInfo.Builder(pageW, pageH, idx + 1).create()
                val page = doc.startPage(info)
                val canvas = page.canvas
                canvas.drawColor(Color.WHITE)
                val scale = minOf(pageW.toFloat() / bmp.width, pageH.toFloat() / bmp.height)
                val drawW = bmp.width * scale
                val drawH = bmp.height * scale
                val left = (pageW - drawW) / 2f
                val top = (pageH - drawH) / 2f
                canvas.drawBitmap(bmp, null, RectF(left, top, left + drawW, top + drawH), Paint(Paint.FILTER_BITMAP_FLAG))
                doc.finishPage(page)
            }
            val outFile = File(context.cacheDir, outputName)
            FileOutputStream(outFile).use { doc.writeTo(it) }
            outFile
        } finally {
            doc.close()
        }
    }

    /**
     * Flatten annotations & irreversible pixelation redactions onto a copy of the original bitmap.
     */
    suspend fun renderFlattenedAnnotations(
        src: Bitmap,
        elements: List<AnnotationElement>,
    ): Bitmap = withContext(Dispatchers.Default) {
        val out = src.copy(Bitmap.Config.ARGB_8888, true)
        val canvas = Canvas(out)

        for (el in elements) {
            when (el) {
                is AnnotationElement.BlurRedaction -> {
                    val left = (el.rect.left * out.width).roundToInt().coerceIn(0, out.width - 1)
                    val top = (el.rect.top * out.height).roundToInt().coerceIn(0, out.height - 1)
                    val right = (el.rect.right * out.width).roundToInt().coerceIn(left + 1, out.width)
                    val bottom = (el.rect.bottom * out.height).roundToInt().coerceIn(top + 1, out.height)
                    val w = right - left
                    val h = bottom - top
                    val crop = Bitmap.createBitmap(out, left, top, w, h)
                    val tiny = Bitmap.createScaledBitmap(crop, (w / 18).coerceAtLeast(3), (h / 18).coerceAtLeast(3), true)
                    val pixelated = Bitmap.createScaledBitmap(tiny, w, h, false)
                    canvas.drawBitmap(pixelated, null, Rect(left, top, right, bottom), Paint().apply { isFilterBitmap = false })
                }
                is AnnotationElement.Stroke -> {
                    if (el.points.size < 2) continue
                    val path = Path().apply {
                        moveTo(el.points[0].x * out.width, el.points[0].y * out.height)
                        for (i in 1 until el.points.size) {
                            lineTo(el.points[i].x * out.width, el.points[i].y * out.height)
                        }
                    }
                    val paint = Paint(Paint.ANTI_ALIAS_FLAG).apply {
                        color = el.color
                        alpha = if (el.isHighlight) 105 else 255
                        style = Paint.Style.STROKE
                        strokeCap = Paint.Cap.ROUND
                        strokeJoin = Paint.Join.ROUND
                        strokeWidth = (el.widthRatio * out.width).coerceAtLeast(4f)
                    }
                    canvas.drawPath(path, paint)
                }
                is AnnotationElement.Box -> {
                    val r = RectF(
                        el.rect.left * out.width,
                        el.rect.top * out.height,
                        el.rect.right * out.width,
                        el.rect.bottom * out.height,
                    )
                    val paint = Paint(Paint.ANTI_ALIAS_FLAG).apply {
                        color = el.color
                        style = Paint.Style.STROKE
                        strokeWidth = (out.width * 0.008f).coerceAtLeast(4f)
                    }
                    canvas.drawRect(r, paint)
                }
                is AnnotationElement.Label -> {
                    val paint = Paint(Paint.ANTI_ALIAS_FLAG).apply {
                        color = el.color
                        textSize = (out.width * 0.045f).coerceAtLeast(24f)
                        isFakeBoldText = true
                        setShadowLayer(4f, 0f, 2f, Color.BLACK)
                    }
                    canvas.drawText(el.text, el.pos.x * out.width, el.pos.y * out.height, paint)
                }
            }
        }
        out
    }

    fun saveBitmapJpeg(context: Context, bmp: Bitmap, prefix: String, quality: Int = 94): File {
        val file = File(context.cacheDir, "${prefix}_${System.currentTimeMillis()}.jpg")
        FileOutputStream(file).use { bmp.compress(Bitmap.CompressFormat.JPEG, quality, it) }
        return file
    }
}
