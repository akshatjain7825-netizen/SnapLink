package com.snaplink.companion

import com.snaplink.companion.core.DeviceNamePolicy
import com.snaplink.companion.document.FullEditState
import com.snaplink.companion.document.ImageAdjustments
import com.snaplink.companion.document.ImageTransform
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test

class CameraAndDevicePolicyTest {
    @Test
    fun deviceNameDefaultsToUserAndSanitizes() {
        assertEquals("User", DeviceNamePolicy.normalize(null))
        assertEquals("User", DeviceNamePolicy.normalize(""))
        assertEquals("User", DeviceNamePolicy.normalize("    "))
        assertEquals("Akshat Phone", DeviceNamePolicy.normalize("  Akshat   Phone  "))
        val longName = "A".repeat(80)
        assertEquals(DeviceNamePolicy.MAX_LENGTH, DeviceNamePolicy.normalize(longName).length)
    }

    @Test
    fun neutralEditStatePreservesOriginal() {
        val neutral = FullEditState()
        assertTrue(neutral.adjustments.isNeutral())
        assertTrue(neutral.transform.isIdentity())
        assertFalse(neutral.hasEdits())

        val adjusted = neutral.copy(adjustments = ImageAdjustments(brightness = 15f))
        assertTrue(adjusted.hasEdits())

        val rotated = neutral.copy(transform = ImageTransform(rotationSteps90 = 1))
        assertTrue(rotated.hasEdits())

        val fullCircle = neutral.copy(transform = ImageTransform(rotationSteps90 = 4))
        assertFalse(fullCircle.hasEdits())
    }
}
