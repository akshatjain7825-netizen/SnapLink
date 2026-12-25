package com.snaplink.companion

import android.content.BroadcastReceiver
import android.content.Context
import android.content.Intent
import android.content.IntentFilter
import android.hardware.usb.UsbAccessory
import android.hardware.usb.UsbManager
import android.net.Uri
import android.os.Build
import android.os.Bundle
import android.provider.OpenableColumns
import android.view.View
import android.widget.Button
import android.widget.EditText
import android.widget.ProgressBar
import android.widget.TextView
import androidx.activity.result.contract.ActivityResultContracts
import androidx.appcompat.app.AppCompatActivity
import androidx.core.view.ViewCompat
import androidx.core.view.WindowInsetsCompat
import java.util.UUID
import java.util.concurrent.Executors
import java.util.concurrent.atomic.AtomicBoolean

/**
 * Modular native SnapLink Kotlin companion:
 * - LAN discovery via NsdManager (_snaplink._tcp.)
 * - Strictly pinned HTTPS QR pairing with AndroidKeyStore AES-256-GCM credential storage
 * - Direct USB transfer via Android Open Accessory (SLU2 chunked binary protocol, no TCP/IP)
 * - Original-quality streaming photo/file transfers with progress and cancellation
 */
class MainActivity : AppCompatActivity() {
    private val ioExec = Executors.newSingleThreadExecutor()
    private val cancelFlag = AtomicBoolean(false)

    private lateinit var credStore: CredentialKeyStore
    private lateinit var pairingClient: PairingClient
    private lateinit var usbTransport: UsbAccessoryTransport
    private lateinit var nsdClient: NsdDiscoveryClient

    private lateinit var statusView: TextView
    private lateinit var lanView: TextView
    private lateinit var pairingView: TextView
    private lateinit var caView: TextView
    private lateinit var pairUrlInput: EditText
    private lateinit var deviceNameInput: EditText
    private lateinit var textInput: EditText
    private lateinit var progressBar: ProgressBar
    private lateinit var cancelBtn: Button

    private val importCaLauncher = registerForActivityResult(ActivityResultContracts.OpenDocument()) { uri ->
        if (uri == null) return@registerForActivityResult
        ioExec.execute {
            try {
                val bytes = contentResolver.openInputStream(uri)?.use { it.readBytes() }
                    ?: throw IllegalStateException("Unable to read CA certificate file.")
                val (_, fingerprint) = pairingClient.parseAndFingerprintCa(bytes)
                credStore.savePinnedCaPem(String(bytes, Charsets.UTF_8), fingerprint)
                runOnUiThread {
                    caView.text = "Pinned CA SHA-256: $fingerprint"
                    statusView.text = "CA certificate pinned. Verify fingerprint matches Windows before pairing."
                }
            } catch (exc: Exception) {
                runOnUiThread { caView.text = "Invalid CA cert: ${exc.message}" }
            }
        }
    }

    private val pickImageLauncher = registerForActivityResult(ActivityResultContracts.GetContent()) { uri ->
        if (uri != null) sendUriOverUsbChunked(uri, kind = "image", fallbackName = "native_capture.jpg", fallbackMime = "image/jpeg")
    }

    private val pickFileLauncher = registerForActivityResult(ActivityResultContracts.OpenDocument()) { uri ->
        if (uri != null) sendUriOverUsbChunked(uri, kind = "file", fallbackName = "shared_file.bin", fallbackMime = "application/octet-stream")
    }

    private val usbReceiver = object : BroadcastReceiver() {
        override fun onReceive(context: Context, intent: Intent) {
            when (intent.action) {
                UsbAccessoryTransport.ACTION_USB_PERMISSION -> {
                    val granted = intent.getBooleanExtra(UsbManager.EXTRA_PERMISSION_GRANTED, false)
                    val acc = getAccessoryFromIntent(intent)
                    if (granted && acc != null) {
                        statusView.text = "USB permission granted — authenticating..."
                        authenticateAccessory(acc)
                    } else if (granted) {
                        statusView.text = "USB permission granted — tap Connect Direct USB"
                    } else {
                        statusView.text = "USB permission denied — tap Connect Direct USB to retry"
                    }
                }
                UsbManager.ACTION_USB_ACCESSORY_DETACHED -> {
                    cancelFlag.set(true)
                    usbTransport.close()
                    setTransferUiActive(false)
                    statusView.text = "Direct USB detached — reconnect cable when ready"
                }
                UsbManager.ACTION_USB_ACCESSORY_ATTACHED -> {
                    val acc = getAccessoryFromIntent(intent) ?: usbTransport.findAttachedAccessory()
                    if (acc != null) {
                        statusView.text = "SnapLink USB accessory attached"
                        connectUsbAccessory()
                    }
                }
            }
        }
    }

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        setContentView(R.layout.activity_main)

        // Android 15 (targetSdk 35) edge-to-edge fix: apply real system-bar & IME insets
        val rootView = findViewById<View>(R.id.root_scroll)
        ViewCompat.setOnApplyWindowInsetsListener(rootView) { view, insets ->
            val bars = insets.getInsets(WindowInsetsCompat.Type.systemBars() or WindowInsetsCompat.Type.ime())
            view.setPadding(bars.left, bars.top, bars.right, bars.bottom)
            insets
        }

        credStore = CredentialKeyStore(this)
        pairingClient = PairingClient()
        usbTransport = UsbAccessoryTransport(this)

        statusView = findViewById(R.id.tv_usb_status)
        lanView = findViewById(R.id.tv_lan_status)
        pairingView = findViewById(R.id.tv_pairing_status)
        caView = findViewById(R.id.tv_ca_status)
        pairUrlInput = findViewById(R.id.et_pair_url)
        deviceNameInput = findViewById(R.id.et_device_name)
        textInput = findViewById(R.id.et_usb_text)
        progressBar = findViewById(R.id.pb_usb_progress)
        cancelBtn = findViewById(R.id.btn_cancel_usb)

        deviceNameInput.setText("${Build.MANUFACTURER} ${Build.MODEL}".trim())
        refreshPairingViews()
        handleIncomingPairingIntent(intent)

        nsdClient = NsdDiscoveryClient(
            context = this,
            onEndpointResolved = { ep ->
                runOnUiThread {
                    lanView.text = "LAN Receiver: ${ep.serviceName} (${ep.host}:${ep.port}, HTTPS=${ep.isHttps})"
                }
            },
            onStatus = { msg -> runOnUiThread { lanView.text = msg } },
        )

        findViewById<Button>(R.id.btn_import_ca).setOnClickListener {
            importCaLauncher.launch(arrayOf("*/*"))
        }
        findViewById<Button>(R.id.btn_pair_https).setOnClickListener {
            startHttpsPairing()
        }
        findViewById<Button>(R.id.btn_unpair).setOnClickListener {
            usbTransport.close()
            credStore.clearCredential()
            refreshPairingViews()
            statusView.text = "Unpaired locally. Re-pair via HTTPS QR before Direct USB auth."
        }
        findViewById<Button>(R.id.btn_connect_usb).setOnClickListener { connectUsbAccessory() }
        findViewById<Button>(R.id.btn_send_text_usb).setOnClickListener {
            val txt = textInput.text.toString()
            if (txt.isBlank()) return@setOnClickListener
            ioExec.execute {
                try {
                    val res = usbTransport.sendText(UUID.randomUUID().toString(), txt)
                    runOnUiThread { statusView.text = "USB Text status: ${res.optString("status")}" }
                } catch (exc: Exception) {
                    runOnUiThread { statusView.text = "USB text error: ${exc.message}" }
                }
            }
        }
        findViewById<Button>(R.id.btn_pick_image_usb).setOnClickListener {
            pickImageLauncher.launch("image/*")
        }
        findViewById<Button>(R.id.btn_pick_file_usb).setOnClickListener {
            pickFileLauncher.launch(arrayOf("*/*"))
        }
        cancelBtn.setOnClickListener {
            cancelFlag.set(true)
            statusView.text = "Canceling active USB transfer..."
        }

        val filter = IntentFilter().apply {
            addAction(UsbAccessoryTransport.ACTION_USB_PERMISSION)
            addAction(UsbManager.ACTION_USB_ACCESSORY_ATTACHED)
            addAction(UsbManager.ACTION_USB_ACCESSORY_DETACHED)
        }
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.TIRAMISU) {
            registerReceiver(usbReceiver, filter, RECEIVER_NOT_EXPORTED)
        } else {
            @Suppress("DEPRECATION")
            registerReceiver(usbReceiver, filter)
        }
        nsdClient.startDiscovery()

        if (intent?.action == UsbManager.ACTION_USB_ACCESSORY_ATTACHED) {
            connectUsbAccessory()
        }
    }

    override fun onNewIntent(intent: Intent) {
        super.onNewIntent(intent)
        setIntent(intent)
        handleIncomingPairingIntent(intent)
        if (intent.action == UsbManager.ACTION_USB_ACCESSORY_ATTACHED) {
            connectUsbAccessory()
        }
    }

    private fun handleIncomingPairingIntent(intent: Intent?) {
        val urlText = when (intent?.action) {
            Intent.ACTION_VIEW -> intent.dataString
            Intent.ACTION_SEND -> intent.getStringExtra(Intent.EXTRA_TEXT)
            else -> null
        } ?: return
        if (urlText.startsWith("https://") && urlText.contains("/pair?token=")) {
            pairUrlInput.setText(urlText.trim())
        }
    }

    private fun refreshPairingViews() {
        val meta = credStore.loadPairingMetadata()
        val hasCred = credStore.loadCredential() != null
        pairingView.text = if (meta != null && hasCred) {
            "Pairing: Paired as '${meta.deviceName}' with ${meta.serverName.ifBlank { meta.baseUrl }} (${meta.deviceId})"
        } else {
            "Pairing: Not paired"
        }
        val fp = credStore.loadPinnedCaFingerprint()
        caView.text = if (fp != null) {
            "Pinned CA SHA-256: $fp"
        } else {
            "Pinned CA: None (import SnapLink-CA.crt from Windows Settings)"
        }
    }

    private fun startHttpsPairing() {
        val url = pairUrlInput.text.toString().trim()
        val caPem = credStore.loadPinnedCaPem()
        if (caPem == null) {
            statusView.text = "Import SnapLink-CA.crt from Windows Settings first (strict TLS required)."
            return
        }
        if (url.isEmpty()) {
            statusView.text = "Paste the HTTPS pairing QR URL first."
            return
        }
        val devName = deviceNameInput.text.toString().trim().ifEmpty { "Android Phone" }
        statusView.text = "Connecting over pinned HTTPS — approve pairing on Windows..."
        ioExec.execute {
            try {
                val res = pairingClient.pairWithPinnedCa(
                    qrUrl = url,
                    caPemBytes = caPem.toByteArray(Charsets.UTF_8),
                    deviceName = devName,
                )
                credStore.saveCredential(res.rawCredential)
                credStore.savePairingMetadata(
                    CredentialKeyStore.PairingMetadata(
                        deviceId = res.deviceId,
                        deviceName = res.deviceName,
                        serverName = res.serverName,
                        baseUrl = res.baseUrl,
                        caFingerprintSha256 = res.caFingerprintSha256,
                    )
                )
                runOnUiThread {
                    refreshPairingViews()
                    statusView.text = "Paired with ${res.serverName}. Direct USB can now authenticate offline!"
                }
            } catch (exc: Exception) {
                runOnUiThread {
                    statusView.text = "Pairing failed: ${exc.message}"
                }
            }
        }
    }

    private fun connectUsbAccessory() {
        val acc: UsbAccessory = usbTransport.findAttachedAccessory() ?: run {
            statusView.text = "No SnapLink AOA USB accessory detected (UsbDk/WinUSB host required)"
            return
        }
        if (!usbTransport.hasPermission(acc)) {
            statusView.text = "Requesting Android USB accessory permission..."
            usbTransport.requestPermission(acc)
            return
        }
        authenticateAccessory(acc)
    }

    private fun authenticateAccessory(acc: UsbAccessory) {
        val cred = credStore.loadCredential() ?: run {
            statusView.text = "Pair device first via HTTPS QR before opening Direct USB"
            return
        }
        ioExec.execute {
            try {
                val ack = usbTransport.openAndAuthenticate(acc, cred)
                runOnUiThread {
                    statusView.text = "Direct USB authenticated offline (${ack.optString("device_name")})"
                }
            } catch (exc: Exception) {
                runOnUiThread {
                    statusView.text = "USB auth failed: ${exc.message}"
                }
            }
        }
    }

    private fun sendUriOverUsbChunked(uri: Uri, kind: String, fallbackName: String, fallbackMime: String) {
        val (displayName, sizeBytes) = queryUriMetadata(uri, fallbackName)
        val mime = contentResolver.getType(uri) ?: fallbackMime
        if (sizeBytes <= 0L) {
            statusView.text = "Cannot determine file size for $displayName"
            return
        }

        cancelFlag.set(false)
        setTransferUiActive(true)
        statusView.text = "Preparing original-quality USB transfer: $displayName ($sizeBytes B)"

        ioExec.execute {
            try {
                val sha256 = usbTransport.computeSha256Streaming {
                    contentResolver.openInputStream(uri) ?: throw IllegalStateException("Cannot open $displayName")
                }
                val result = usbTransport.sendStreamChunked(
                    openStream = {
                        contentResolver.openInputStream(uri) ?: throw IllegalStateException("Cannot open $displayName")
                    },
                    transferId = UUID.randomUUID().toString(),
                    filename = displayName,
                    mimeType = mime,
                    totalSize = sizeBytes,
                    kind = kind,
                    expectedSha256 = sha256,
                    isCancelled = { cancelFlag.get() },
                    onProgress = { sent, total ->
                        val pct = ((sent * 100L) / total).toInt().coerceIn(0, 100)
                        runOnUiThread {
                            progressBar.progress = pct
                            statusView.text = "USB sending $displayName: $pct% ($sent/$total B)"
                        }
                    },
                )
                runOnUiThread {
                    setTransferUiActive(false)
                    statusView.text = "USB transfer ${result.optString("status")}: ${result.optString("saved_filename", displayName)}"
                }
            } catch (exc: Exception) {
                runOnUiThread {
                    setTransferUiActive(false)
                    statusView.text = "USB transfer failed: ${exc.message}"
                }
            }
        }
    }

    private fun setTransferUiActive(active: Boolean) {
        progressBar.visibility = if (active) View.VISIBLE else View.GONE
        cancelBtn.visibility = if (active) View.VISIBLE else View.GONE
        if (!active) progressBar.progress = 0
    }

    private fun queryUriMetadata(uri: Uri, fallbackName: String): Pair<String, Long> {
        var name = fallbackName
        var size = -1L
        contentResolver.query(uri, arrayOf(OpenableColumns.DISPLAY_NAME, OpenableColumns.SIZE), null, null, null)?.use { c ->
            if (c.moveToFirst()) {
                val nIdx = c.getColumnIndex(OpenableColumns.DISPLAY_NAME)
                val sIdx = c.getColumnIndex(OpenableColumns.SIZE)
                if (nIdx >= 0 && !c.isNull(nIdx)) name = c.getString(nIdx)
                if (sIdx >= 0 && !c.isNull(sIdx)) size = c.getLong(sIdx)
            }
        }
        return name to size
    }

    private fun getAccessoryFromIntent(intent: Intent): UsbAccessory? {
        return if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.TIRAMISU) {
            intent.getParcelableExtra(UsbManager.EXTRA_ACCESSORY, UsbAccessory::class.java)
        } else {
            @Suppress("DEPRECATION")
            intent.getParcelableExtra(UsbManager.EXTRA_ACCESSORY)
        }
    }

    override fun onDestroy() {
        super.onDestroy()
        cancelFlag.set(true)
        nsdClient.stopDiscovery()
        usbTransport.close()
        unregisterReceiver(usbReceiver)
        ioExec.shutdownNow()
    }
}
