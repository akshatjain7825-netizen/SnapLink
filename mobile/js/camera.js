/**
 * CameraController manages live getUserMedia streams, camera switching,
 * torch capability detection, and high-resolution still capture.
 */
export class CameraController {
  constructor(videoElement) {
    this.video = videoElement;
    this.stream = null;
    this.facingMode = "environment";
    this.videoDevices = [];
    this.activeDeviceIndex = 0;
    this.torchSupported = false;
    this.torchEnabled = false;
  }

  static isLiveCameraSupported() {
    return Boolean(
      window.isSecureContext &&
      navigator.mediaDevices &&
      typeof navigator.mediaDevices.getUserMedia === "function"
    );
  }

  async refreshDevices() {
    if (!navigator.mediaDevices || typeof navigator.mediaDevices.enumerateDevices !== "function") {
      this.videoDevices = [];
      return [];
    }
    const devices = await navigator.mediaDevices.enumerateDevices();
    this.videoDevices = devices.filter((d) => d.kind === "videoinput");
    return this.videoDevices;
  }

  canSwitchCamera() {
    return this.videoDevices.length > 1;
  }

  async start(preferredDeviceId = null) {
    if (!CameraController.isLiveCameraSupported()) {
      const reason = window.isSecureContext
        ? "This browser does not support live camera access (getUserMedia)."
        : "Live browser camera requires trusted HTTPS. Install SnapLink-CA.crt or use the System Camera fallback below.";
      const err = new Error(reason);
      err.code = window.isSecureContext ? "unsupported" : "insecure_context";
      throw err;
    }

    this.stop();

    const videoConstraints = preferredDeviceId
      ? {
          deviceId: { exact: preferredDeviceId },
          width: { ideal: 3840 },
          height: { ideal: 2160 },
        }
      : {
          facingMode: { ideal: this.facingMode },
          width: { ideal: 3840 },
          height: { ideal: 2160 },
        };

    try {
      this.stream = await navigator.mediaDevices.getUserMedia({
        audio: false,
        video: videoConstraints,
      });
    } catch (err) {
      const mapped = new Error(this._mapCameraError(err));
      mapped.code = err?.name || "camera_error";
      throw mapped;
    }

    this.video.srcObject = this.stream;
    await this.video.play();

    await this.refreshDevices();
    const track = this._activeVideoTrack();
    if (track) {
      const settings = typeof track.getSettings === "function" ? track.getSettings() : {};
      if (settings.deviceId && this.videoDevices.length > 0) {
        const idx = this.videoDevices.findIndex((d) => d.deviceId === settings.deviceId);
        if (idx >= 0) {
          this.activeDeviceIndex = idx;
        }
      }
      const caps = typeof track.getCapabilities === "function" ? track.getCapabilities() : {};
      this.torchSupported = Boolean(caps && caps.torch);
      this.torchEnabled = false;
    } else {
      this.torchSupported = false;
      this.torchEnabled = false;
    }
  }

  async switchCamera() {
    await this.refreshDevices();
    if (this.videoDevices.length > 1) {
      this.activeDeviceIndex = (this.activeDeviceIndex + 1) % this.videoDevices.length;
      const nextDevice = this.videoDevices[this.activeDeviceIndex];
      await this.start(nextDevice.deviceId);
      return;
    }
    this.facingMode = this.facingMode === "environment" ? "user" : "environment";
    await this.start();
  }

  async setTorch(enabled) {
    const track = this._activeVideoTrack();
    if (!track || !this.torchSupported) {
      return false;
    }
    await track.applyConstraints({
      advanced: [{ torch: Boolean(enabled) }],
    });
    this.torchEnabled = Boolean(enabled);
    return this.torchEnabled;
  }

  async captureBlob() {
    const track = this._activeVideoTrack();
    if (!track) {
      throw new Error("Camera stream is not active.");
    }

    // Prefer ImageCapture.takePhoto() when available for full-sensor JPEG output
    if (typeof window.ImageCapture === "function") {
      try {
        const imageCapture = new window.ImageCapture(track);
        const photoBlob = await imageCapture.takePhoto();
        if (photoBlob && photoBlob.size > 0) {
          const ext = photoBlob.type === "image/png" ? "png" : "jpg";
          return {
            blob: photoBlob,
            filename: `snaplink_cam_${Date.now()}.${ext}`,
            source: "image_capture",
          };
        }
      } catch {
        // Fall through cleanly to video frame canvas capture
      }
    }

    const width = this.video.videoWidth;
    const height = this.video.videoHeight;
    if (!width || !height) {
      throw new Error("Camera frame dimensions are not ready yet.");
    }

    const canvas = document.createElement("canvas");
    canvas.width = width;
    canvas.height = height;
    const ctx = canvas.getContext("2d");
    if (!ctx) {
      throw new Error("Could not initialize capture canvas.");
    }
    ctx.drawImage(this.video, 0, 0, width, height);

    const blob = await new Promise((resolve, reject) => {
      canvas.toBlob(
        (result) => {
          if (result) {
            resolve(result);
          } else {
            reject(new Error("Failed to encode captured frame."));
          }
        },
        "image/jpeg",
        0.95
      );
    });

    return {
      blob,
      filename: `snaplink_frame_${Date.now()}.jpg`,
      source: "video_frame",
    };
  }

  stop() {
    if (this.stream) {
      for (const track of this.stream.getTracks()) {
        try {
          track.stop();
        } catch {
          // Ignore track stop errors during cleanup
        }
      }
      this.stream = null;
    }
    if (this.video) {
      this.video.srcObject = null;
    }
    this.torchSupported = false;
    this.torchEnabled = false;
  }

  _activeVideoTrack() {
    if (!this.stream) {
      return null;
    }
    const tracks = this.stream.getVideoTracks();
    return tracks.length > 0 ? tracks[0] : null;
  }

  _mapCameraError(err) {
    const name = err?.name || "";
    if (name === "NotAllowedError" || name === "PermissionDeniedError") {
      return "Camera permission denied. Allow camera access in browser site settings or use System Camera below.";
    }
    if (name === "NotFoundError" || name === "DevicesNotFoundError") {
      return "No camera hardware was detected on this device.";
    }
    if (name === "NotReadableError" || name === "TrackStartError") {
      return "Camera is currently in use by another app. Close other camera apps or use System Camera below.";
    }
    return err?.message || "Unable to start live camera preview.";
  }
}
