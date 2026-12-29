package com.snaplink.companion.document

/**
 * Single shared coordinate transformation system for image previews, freeform crop,
 * annotations, privacy redaction, and full-resolution export.
 *
 * Solves letterboxing/padding offsets under ContentScale.Fit deterministically:
 * - Forward mapping: normalized image (u, v) in [0..1] -> preview screen (sx, sy) px.
 * - Inverse mapping: preview screen (sx, sy) px -> normalized image (u, v) in [0..1].
 */
data class ImageViewportBounds(
    val left: Float,
    val top: Float,
    val right: Float,
    val bottom: Float,
) {
    val width: Float get() = (right - left).coerceAtLeast(1f)
    val height: Float get() = (bottom - top).coerceAtLeast(1f)
}

object ImageViewportMapper {
    /**
     * Compute the exact rendered pixel rectangle of an image drawn with ContentScale.Fit
     * centered inside a container of size (containerWidth x containerHeight).
     */
    fun computeFitBounds(
        containerWidth: Float,
        containerHeight: Float,
        imageWidth: Float,
        imageHeight: Float,
    ): ImageViewportBounds {
        if (containerWidth <= 0f || containerHeight <= 0f || imageWidth <= 0f || imageHeight <= 0f) {
            return ImageViewportBounds(0f, 0f, containerWidth.coerceAtLeast(1f), containerHeight.coerceAtLeast(1f))
        }
        val scale = minOf(containerWidth / imageWidth, containerHeight / imageHeight)
        val drawW = imageWidth * scale
        val drawH = imageHeight * scale
        val left = (containerWidth - drawW) / 2f
        val top = (containerHeight - drawH) / 2f
        return ImageViewportBounds(left, top, left + drawW, top + drawH)
    }

    /**
     * Inverse transform: convert screen/touch px (sx, sy) into clamped normalized image coords (u, v).
     */
    fun screenToNormalizedImage(
        sx: Float,
        sy: Float,
        bounds: ImageViewportBounds,
    ): Pair<Float, Float> {
        val u = ((sx - bounds.left) / bounds.width).coerceIn(0f, 1f)
        val v = ((sy - bounds.top) / bounds.height).coerceIn(0f, 1f)
        return u to v
    }

    /**
     * Forward transform: convert normalized image coords (u, v) into screen px (sx, sy).
     */
    fun normalizedImageToScreen(
        u: Float,
        v: Float,
        bounds: ImageViewportBounds,
    ): Pair<Float, Float> {
        return (bounds.left + u * bounds.width) to (bounds.top + v * bounds.height)
    }

    /**
     * Clamp and enforce minimum dimensions on a normalized crop rectangle.
     */
    fun clampCropRect(
        left: Float,
        top: Float,
        right: Float,
        bottom: Float,
        minSize: Float = 0.10f,
    ): NormalizedRect {
        val l = left.coerceIn(0f, 1f - minSize)
        val t = top.coerceIn(0f, 1f - minSize)
        val r = right.coerceIn(l + minSize, 1f)
        val b = bottom.coerceIn(t + minSize, 1f)
        return NormalizedRect(l, t, r, b)
    }

    /**
     * Convert a normalized crop rect into exact pixel bounds inside a source bitmap.
     */
    fun cropToPixelBounds(
        rect: NormalizedRect,
        imageWidth: Int,
        imageHeight: Int,
    ): IntArray {
        val l = (rect.left * imageWidth).toInt().coerceIn(0, (imageWidth - 1).coerceAtLeast(0))
        val t = (rect.top * imageHeight).toInt().coerceIn(0, (imageHeight - 1).coerceAtLeast(0))
        val r = (rect.right * imageWidth).toInt().coerceIn(l + 1, imageWidth.coerceAtLeast(l + 1))
        val b = (rect.bottom * imageHeight).toInt().coerceIn(t + 1, imageHeight.coerceAtLeast(t + 1))
        return intArrayOf(l, t, r, b)
    }
}
