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
import kotlin.math.atan2
import kotlin.math.cos
import kotlin.math.hypot
import kotlin.math.roundToInt
import kotlin.math.sin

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

enum class CropAspect(val label: String, val ratio: Float?) {
    FREE("Free", null),
    SQUARE("1:1", 1f),
    R_4_3("4:3", 4f / 3f),
    R_3_4("3:4", 3f / 4f),
    R_16_9("16:9", 16f / 9f),
    R_9_16("9:16", 9f / 16f),
}

enum class AnnotationTool(val label: String) {
    PEN("Pen"),
    HIGHLIGHT("Highlight"),
    LINE("Line"),
    ARROW("Arrow"),
    RECT("Box"),
    CIRCLE("Circle"),
    TEXT("Text"),
    BLUR("Blur"),
    PIXELATE("Pixelate"),
    REDACT("Redact"),
    ERASER("Eraser"),
}

data class ImageAdjustments(
    val brightness: Float = 0f,     // -100..+100
    val contrast: Float = 1f,       // 0.5..2.0
    val saturation: Float = 1f,     // 0.0..2.0
    val exposureEv: Float = 0f,     // -2..+2
    val warmth: Float = 0f,         // -1..+1
    val highlights: Float = 0f,     // -1..+1
    val shadows: Float = 0f,        // -1..+1
    val sharpness: Float = 0f,      // 0..1
    val grayscale: Boolean = false,
) {
    fun isNeutral(): Boolean =
        brightness == 0f && contrast == 1f && saturation == 1f &&
            exposureEv == 0f && warmth == 0f && highlights == 0f &&
            shadows == 0f && sharpness == 0f && !grayscale
}

data class NormalizedRect(
    val left: Float = 0f,
    val top: Float = 0f,
    val right: Float = 1f,
    val bottom: Float = 1f,
)

data class ImageTransform(
    val rotationSteps90: Int = 0,   // multiples of 90 deg clockwise
    val straightenDeg: Float = 0f,  // -45..+45
    val flipHorizontal: Boolean = false,
    val flipVertical: Boolean = false,
    val cropNormalized: NormalizedRect = NormalizedRect(),
) {
    fun isIdentity(): Boolean =
        (rotationSteps90 % 4 == 0) && straightenDeg == 0f &&
            !flipHorizontal && !flipVertical &&
            cropNormalized.left <= 0.001f && cropNormalized.top <= 0.001f &&
            cropNormalized.right >= 0.999f && cropNormalized.bottom >= 0.999f
}

sealed interface AnnotationElement {
    data class Stroke(
        val points: List<PointF>,
        val color: Int,
        val widthRatio: Float,
        val isHighlight: Boolean,
    ) : AnnotationElement

    data class Line(
        val start: PointF,
        val end: PointF,
        val color: Int,
        val widthRatio: Float,
        val hasArrow: Boolean,
    ) : AnnotationElement

    data class Shape(
        val rect: RectF,
        val color: Int,
        val widthRatio: Float,
        val isCircle: Boolean,
    ) : AnnotationElement

    data class PrivacyMask(
        val rect: RectF,
        val mode: PrivacyMode,
        val intensity: Float = 0.6f, // 0.2..1.0
    ) : AnnotationElement

    data class Label(
        val text: String,
        val pos: PointF,
        val color: Int,
        val sizeRatio: Float = 0.045f,
    ) : AnnotationElement
}

enum class PrivacyMode { BLUR, PIXELATE, OPAQUE }

data class FullEditState(
    val adjustments: ImageAdjustments = ImageAdjustments(),
    val transform: ImageTransform = ImageTransform(),
    val annotations: List<AnnotationElement> = emptyList(),
) {
    fun hasEdits(): Boolean =
        !adjustments.isNeutral() || !transform.isIdentity() || annotations.isNotEmpty()
}

object ExifOrientationHelper {
    /**
     * Build the exact transformation matrix for all 8 EXIF orientations,
     * including horizontal/vertical flips and transposes (critical for front camera selfies).
     */
    fun matrixForOrientation(orientation: Int): Matrix {
        val m = Matrix()
        when (orientation) {
            ExifInterface.ORIENTATION_FLIP_HORIZONTAL -> m.setScale(-1f, 1f)
            ExifInterface.ORIENTATION_ROTATE_180 -> m.setRotate(180f)
            ExifInterface.ORIENTATION_FLIP_VERTICAL -> {
                m.setRotate(180f)
                m.postScale(-1f, 1f)
            }
            ExifInterface.ORIENTATION_TRANSPOSE -> {
                m.setRotate(90f)
                m.postScale(-1f, 1f)
            }
            ExifInterface.ORIENTATION_ROTATE_90 -> m.setRotate(90f)
            ExifInterface.ORIENTATION_TRANSVERSE -> {
                m.setRotate(-90f)
                m.postScale(-1f, 1f)
            }
            ExifInterface.ORIENTATION_ROTATE_270 -> m.setRotate(-90f)
            else -> Unit
        }
        return m
    }
}

object DocumentProcessor {
    private val textRecognizer by lazy {
        TextRecognition.getClient(TextRecognizerOptions.DEFAULT_OPTIONS)
    }

    /**
     * Decode a bitmap honoring all 8 EXIF orientations (never modifies the original file).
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

        val orientation = runCatching {
            context.contentResolver.openInputStream(uri)?.use { inp ->
                ExifInterface(inp).getAttributeInt(
                    ExifInterface.TAG_ORIENTATION,
                    ExifInterface.ORIENTATION_NORMAL,
                )
            } ?: ExifInterface.ORIENTATION_NORMAL
        }.getOrDefault(ExifInterface.ORIENTATION_NORMAL)

        if (orientation == ExifInterface.ORIENTATION_NORMAL || orientation == ExifInterface.ORIENTATION_UNDEFINED) {
            return raw
        }
        val m = ExifOrientationHelper.matrixForOrientation(orientation)
        return Bitmap.createBitmap(raw, 0, 0, raw.width, raw.height, m, true)
    }

    fun rotateBitmap(src: Bitmap, degrees: Float): Bitmap {
        val m = Matrix().apply { postRotate(degrees) }
        return Bitmap.createBitmap(src, 0, 0, src.width, src.height, m, true)
    }

    fun buildAdjustmentColorMatrix(adj: ImageAdjustments): ColorMatrix {
        val cm = ColorMatrix()

        // Exposure multiplier + brightness + shadows/highlights bias
        val evScale = Math.pow(2.0, adj.exposureEv.toDouble()).toFloat()
        val c = adj.contrast * evScale
        val t = (1f - adj.contrast) * 128f + adj.brightness + (adj.shadows * 35f) - (adj.highlights * 20f)
        val warmR = 1f + (adj.warmth * 0.14f)
        val warmB = 1f - (adj.warmth * 0.14f)

        cm.postConcat(
            ColorMatrix(
                floatArrayOf(
                    c * warmR, 0f, 0f, 0f, t,
                    0f, c, 0f, 0f, t,
                    0f, 0f, c * warmB, 0f, t,
                    0f, 0f, 0f, 1f, 0f,
                ),
            ),
        )
        if (adj.grayscale) {
            cm.postConcat(ColorMatrix().apply { setSaturation(0f) })
        } else if (adj.saturation != 1f) {
            cm.postConcat(ColorMatrix().apply { setSaturation(adj.saturation) })
        }
        return cm
    }

    /**
     * Render non-destructive edits (transform, crop, color adjustments, flattened annotations &
     * irreversible privacy masks) onto a fresh bitmap. Original file is never modified.
     */
    suspend fun renderFullEdits(
        src: Bitmap,
        state: FullEditState,
    ): Bitmap = withContext(Dispatchers.Default) {
        var working = src
        val tf = state.transform

        // 1. Rotate / flip / straighten
        val totalRot = ((tf.rotationSteps90 % 4) * 90f) + tf.straightenDeg
        if (totalRot != 0f || tf.flipHorizontal || tf.flipVertical) {
            val m = Matrix()
            m.postScale(if (tf.flipHorizontal) -1f else 1f, if (tf.flipVertical) -1f else 1f)
            m.postRotate(totalRot)
            working = Bitmap.createBitmap(working, 0, 0, working.width, working.height, m, true)
        }

        // 2. Crop normalized rect
        val cr = tf.cropNormalized
        val cl = (cr.left * working.width).roundToInt().coerceIn(0, working.width - 1)
        val ct = (cr.top * working.height).roundToInt().coerceIn(0, working.height - 1)
        val crPx = (cr.right * working.width).roundToInt().coerceIn(cl + 1, working.width)
        val cbPx = (cr.bottom * working.height).roundToInt().coerceIn(ct + 1, working.height)
        if (cl > 0 || ct > 0 || crPx < working.width || cbPx < working.height) {
            working = Bitmap.createBitmap(working, cl, ct, crPx - cl, cbPx - ct)
        }

        // 3. Apply color adjustments onto mutable ARGB output
        val out = Bitmap.createBitmap(working.width, working.height, Bitmap.Config.ARGB_8888)
        val canvas = Canvas(out)
        val paint = Paint(Paint.ANTI_ALIAS_FLAG or Paint.FILTER_BITMAP_FLAG)
        if (!state.adjustments.isNeutral()) {
            paint.colorFilter = ColorMatrixColorFilter(buildAdjustmentColorMatrix(state.adjustments))
        }
        canvas.drawBitmap(working, 0f, 0f, paint)

        // Subtle sharpness boost via unsharp overlay when requested
        if (state.adjustments.sharpness > 0.05f) {
            val sharpPaint = Paint(Paint.FILTER_BITMAP_FLAG).apply {
                alpha = (state.adjustments.sharpness * 70f).roundToInt().coerceIn(0, 70)
                colorFilter = ColorMatrixColorFilter(
                    ColorMatrix(
                        floatArrayOf(
                            1.3f, 0f, 0f, 0f, -20f,
                            0f, 1.3f, 0f, 0f, -20f,
                            0f, 0f, 1.3f, 0f, -20f,
                            0f, 0f, 0f, 1f, 0f,
                        ),
                    ),
                )
            }
            canvas.drawBitmap(working, 0f, 0f, sharpPaint)
        }

        // 4. Flatten annotations & irreversible privacy masks into the raster pixels
        for (el in state.annotations) {
            when (el) {
                is AnnotationElement.PrivacyMask -> {
                    val left = (el.rect.left * out.width).roundToInt().coerceIn(0, out.width - 1)
                    val top = (el.rect.top * out.height).roundToInt().coerceIn(0, out.height - 1)
                    val right = (el.rect.right * out.width).roundToInt().coerceIn(left + 1, out.width)
                    val bottom = (el.rect.bottom * out.height).roundToInt().coerceIn(top + 1, out.height)
                    val w = right - left
                    val h = bottom - top
                    when (el.mode) {
                        PrivacyMode.OPAQUE -> {
                            canvas.drawRect(
                                Rect(left, top, right, bottom),
                                Paint().apply { color = Color.BLACK; style = Paint.Style.FILL },
                            )
                        }
                        PrivacyMode.PIXELATE, PrivacyMode.BLUR -> {
                            val blockDiv = (10 + (el.intensity * 24f)).roundToInt().coerceIn(8, 40)
                            val crop = Bitmap.createBitmap(out, left, top, w, h)
                            val tiny = Bitmap.createScaledBitmap(
                                crop,
                                (w / blockDiv).coerceAtLeast(2),
                                (h / blockDiv).coerceAtLeast(2),
                                true,
                            )
                            val smooth = el.mode == PrivacyMode.BLUR
                            val masked = Bitmap.createScaledBitmap(tiny, w, h, smooth)
                            canvas.drawBitmap(
                                masked,
                                null,
                                Rect(left, top, right, bottom),
                                Paint().apply { isFilterBitmap = smooth },
                            )
                        }
                    }
                }
                is AnnotationElement.Stroke -> if (el.points.size >= 2) {
                    val path = Path().apply {
                        moveTo(el.points[0].x * out.width, el.points[0].y * out.height)
                        for (i in 1 until el.points.size) {
                            lineTo(el.points[i].x * out.width, el.points[i].y * out.height)
                        }
                    }
                    canvas.drawPath(
                        path,
                        Paint(Paint.ANTI_ALIAS_FLAG).apply {
                            color = el.color
                            alpha = if (el.isHighlight) 105 else 255
                            style = Paint.Style.STROKE
                            strokeCap = Paint.Cap.ROUND
                            strokeJoin = Paint.Join.ROUND
                            strokeWidth = (el.widthRatio * out.width).coerceAtLeast(4f)
                        },
                    )
                }
                is AnnotationElement.Line -> {
                    val sx = el.start.x * out.width
                    val sy = el.start.y * out.height
                    val ex = el.end.x * out.width
                    val ey = el.end.y * out.height
                    val sw = (el.widthRatio * out.width).coerceAtLeast(4f)
                    val lp = Paint(Paint.ANTI_ALIAS_FLAG).apply {
                        color = el.color
                        style = Paint.Style.STROKE
                        strokeCap = Paint.Cap.ROUND
                        strokeWidth = sw
                    }
                    canvas.drawLine(sx, sy, ex, ey, lp)
                    if (el.hasArrow) {
                        val angle = atan2((ey - sy).toDouble(), (ex - sx).toDouble())
                        val headLen = (sw * 4.2f).coerceAtLeast(22f)
                        val a1 = angle - Math.toRadians(28.0)
                        val a2 = angle + Math.toRadians(28.0)
                        canvas.drawLine(ex, ey, (ex - headLen * cos(a1)).toFloat(), (ey - headLen * sin(a1)).toFloat(), lp)
                        canvas.drawLine(ex, ey, (ex - headLen * cos(a2)).toFloat(), (ey - headLen * sin(a2)).toFloat(), lp)
                    }
                }
                is AnnotationElement.Shape -> {
                    val r = RectF(
                        el.rect.left * out.width,
                        el.rect.top * out.height,
                        el.rect.right * out.width,
                        el.rect.bottom * out.height,
                    )
                    val sp = Paint(Paint.ANTI_ALIAS_FLAG).apply {
                        color = el.color
                        style = Paint.Style.STROKE
                        strokeWidth = (el.widthRatio * out.width).coerceAtLeast(4f)
                    }
                    if (el.isCircle) canvas.drawOval(r, sp) else canvas.drawRect(r, sp)
                }
                is AnnotationElement.Label -> {
                    canvas.drawText(
                        el.text,
                        el.pos.x * out.width,
                        el.pos.y * out.height,
                        Paint(Paint.ANTI_ALIAS_FLAG).apply {
                            color = el.color
                            textSize = (el.sizeRatio * out.width).coerceAtLeast(24f)
                            isFakeBoldText = true
                            setShadowLayer(4f, 0f, 2f, Color.BLACK)
                        },
                    )
                }
            }
        }
        out
    }

    fun defaultDocumentCorners(): List<PointF> = listOf(
        PointF(0.08f, 0.08f),
        PointF(0.92f, 0.08f),
        PointF(0.92f, 0.92f),
        PointF(0.08f, 0.92f),
    )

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
        val matrix = Matrix().apply { setPolyToPoly(srcArr, 0, dstArr, 0, 4) }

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

    suspend fun buildPdf(
        context: Context,
        pages: List<Pair<Bitmap, Float>>,
        pageSize: PdfPageSize,
        outputName: String = "SnapLink_Scan_${System.currentTimeMillis()}.pdf",
        landscape: Boolean = false,
    ): File = withContext(Dispatchers.IO) {
        require(pages.isNotEmpty()) { "Add at least one page to create a PDF." }
        val safeName = outputName.trim().ifEmpty { "SnapLink_Scan_${System.currentTimeMillis()}" }
            .let { if (it.endsWith(".pdf", ignoreCase = true)) it else "$it.pdf" }
            .replace(Regex("[^a-zA-Z0-9._ -]"), "_")
        val doc = PdfDocument()
        try {
            pages.forEachIndexed { idx, (rawBmp, rot) ->
                val bmp = if (rot != 0f) rotateBitmap(rawBmp, rot) else rawBmp
                val baseW = if (pageSize == PdfPageSize.FIT) bmp.width.coerceAtMost(1800) else pageSize.widthPt
                val baseH = if (pageSize == PdfPageSize.FIT) bmp.height.coerceAtMost(2400) else pageSize.heightPt
                val pageW = if (landscape && pageSize != PdfPageSize.FIT) maxOf(baseW, baseH) else baseW
                val pageH = if (landscape && pageSize != PdfPageSize.FIT) minOf(baseW, baseH) else baseH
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
            val outFile = File(context.cacheDir, safeName)
            FileOutputStream(outFile).use { doc.writeTo(it) }
            outFile
        } finally {
            doc.close()
        }
    }

    fun saveBitmapJpeg(context: Context, bmp: Bitmap, prefix: String, quality: Int = 95): File {
        val file = File(context.cacheDir, "${prefix}_${System.currentTimeMillis()}.jpg")
        FileOutputStream(file).use { bmp.compress(Bitmap.CompressFormat.JPEG, quality, it) }
        return file
    }
}
