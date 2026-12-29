package com.snaplink.companion

import com.snaplink.companion.document.ImageViewportMapper
import org.junit.Assert.assertEquals
import org.junit.Assert.assertTrue
import org.junit.Test

class CoordinateMapperTest {
    @Test
    fun fitBoundsAccountsForVerticalLetterboxing() {
        // Landscape 4:3 image (1200x900) inside portrait phone container (1000x2000)
        val b = ImageViewportMapper.computeFitBounds(1000f, 2000f, 1200f, 900f)
        assertEquals(0f, b.left, 0.01f)
        assertEquals(1000f, b.right, 0.01f)
        assertEquals(750f, b.height, 0.01f)
        assertEquals(625f, b.top, 0.01f) // (2000 - 750) / 2
        assertEquals(1375f, b.bottom, 0.01f)

        // Touch at top edge of actual rendered image maps to v=0, NOT negative or ~0.31!
        val (uTop, vTop) = ImageViewportMapper.screenToNormalizedImage(500f, 625f, b)
        assertEquals(0.5f, uTop, 0.001f)
        assertEquals(0f, vTop, 0.001f)

        // Touch in black bar above image clamps safely to v=0
        val (_, vBar) = ImageViewportMapper.screenToNormalizedImage(500f, 100f, b)
        assertEquals(0f, vBar, 0.001f)

        // Forward and inverse round-trip identically
        val (sx, sy) = ImageViewportMapper.normalizedImageToScreen(0.25f, 0.75f, b)
        val (u2, v2) = ImageViewportMapper.screenToNormalizedImage(sx, sy, b)
        assertEquals(0.25f, u2, 0.001f)
        assertEquals(0.75f, v2, 0.001f)
    }

    @Test
    fun fitBoundsAccountsForHorizontalLetterboxing() {
        // Tall portrait image (600x1200) inside landscape container (1600x800)
        val b = ImageViewportMapper.computeFitBounds(1600f, 800f, 600f, 1200f)
        assertEquals(400f, b.width, 0.01f)
        assertEquals(600f, b.left, 0.01f)
        assertEquals(1000f, b.right, 0.01f)
        assertEquals(0f, b.top, 0.01f)
        assertEquals(800f, b.bottom, 0.01f)
    }

    @Test
    fun cropClampEnforcesMinSizeAndImagePixelBounds() {
        val c = ImageViewportMapper.clampCropRect(-0.2f, 0.95f, 0.01f, 1.5f, minSize = 0.1f)
        assertEquals(0f, c.left, 0.001f)
        assertTrue((c.right - c.left) >= 0.099f)
        assertTrue((c.bottom - c.top) >= 0.099f)
        assertEquals(1f, c.bottom, 0.001f)

        val px = ImageViewportMapper.cropToPixelBounds(c, 4000, 3000)
        assertEquals(0, px[0])
        assertTrue(px[2] > px[0])
        assertEquals(3000, px[3])
    }
}
