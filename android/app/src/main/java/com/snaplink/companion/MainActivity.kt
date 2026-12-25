package com.snaplink.companion

import android.content.BroadcastReceiver
import android.content.Context
import android.content.Intent
import android.content.IntentFilter
import android.hardware.usb.UsbAccessory
import android.hardware.usb.UsbManager
import android.os.Build
import android.os.Bundle
import android.widget.Button
import android.widget.EditText
import android.widget.TextView
import androidx.activity.result.contract.ActivityResultContracts
import androidx.appcompat.app.AppCompatActivity
import java.util.UUID
import java.util.concurrent.Executors

/**
 * Modular native SnapLink Kotlin companion:
 * - LAN discovery via NsdManager (_snaplink._tcp.)
 * - Direct USB transfer via Android Open Accessory (SLU2 binary protocol, no TCP/IP)
 * - Native photo/file/text transfer entry points & AndroidKeyStore credential protection
 */
class MainActivity : AppCompatActivity() {
    private val ioExec = Executors.newSingleThreadExecutor()
    private lateinit var credStore: CredentialKeyStore
    private lateinit var usbTransport: UsbAccessoryTransport
    private lateinit var nsdClient: NsdDiscoveryClient

    private lateinit var statusView: TextView
    private lateinit var lanView: TextView
    private lateinit var textInput: EditText

    private val pickImageLauncher = registerForActivityResult(ActivityResultContracts.GetContent()) { uri ->
        if (uri == null) return@registerForActivityResult
        ioExec.execute {
            try {
                val bytes = contentResolver.openInputStream(uri)?.use { it.readBytes() } ?: return@execute
                val meta = usbTransport.sendImage(UUID.randomUUID().toString(), "native_capture.jpg", bytes)
                runOnUiThread {
                    statusView.text = "USB Sent image: ${meta.optString("status")}"
                }
            } catch (exc: Exception) {
                runOnUiThread { statusView.text = "USB send failed: ${exc.message}" }
            }
        }
    }

    private val usbReceiver = object : BroadcastReceiver() {
        override fun onReceive(context: Context, intent: Intent) {
            if (intent.action == UsbAccessoryTransport.ACTION_USB_PERMISSION) {
                val granted = intent.getBooleanExtra(UsbManager.EXTRA_PERMISSION_GRANTED, false)
                statusView.text = if (granted) "USB permission granted — ready to authenticate" else "USB permission denied"
            } else if (intent.action == UsbManager.ACTION_USB_ACCESSORY_DETACHED) {
                usbTransport.close()
                statusView.text = "Direct USB detached"
            }
        }
    }

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        setContentView(R.layout.activity_main)

        credStore = CredentialKeyStore(this)
        usbTransport = UsbAccessoryTransport(this)
        statusView = findViewById(R.id.tv_usb_status)
        lanView = findViewById(R.id.tv_lan_status)
        textInput = findViewById(R.id.et_usb_text)

        nsdClient = NsdDiscoveryClient(
            context = this,
            onEndpointResolved = { ep ->
                runOnUiThread {
                    lanView.text = "LAN Receiver: ${ep.serviceName} (${ep.host}:${ep.port}, HTTPS=${ep.isHttps})"
                }
            },
            onStatus = { msg -> runOnUiThread { lanView.text = msg } },
        )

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

        val filter = IntentFilter().apply {
            addAction(UsbAccessoryTransport.ACTION_USB_PERMISSION)
            addAction(UsbManager.ACTION_USB_ACCESSORY_DETACHED)
        }
        if (Build.VERSION.SDK_INT >= 33) {
            registerReceiver(usbReceiver, filter, RECEIVER_NOT_EXPORTED)
        } else {
            @Suppress("DEPRECATION")
            registerReceiver(usbReceiver, filter)
        }
        nsdClient.startDiscovery()
    }

    private fun connectUsbAccessory() {
        val acc: UsbAccessory = usbTransport.findAttachedAccessory() ?: run {
            statusView.text = "No SnapLink AOA USB accessory detected (WinUSB host required)"
            return
        }
        if (!usbTransport.hasPermission(acc)) {
            usbTransport.requestPermission(acc)
            return
        }
        val cred = credStore.loadCredential() ?: run {
            statusView.text = "Pair device first via HTTPS QR before opening Direct USB"
            return
        }
        ioExec.execute {
            try {
                val ack = usbTransport.openAndAuthenticate(acc, cred)
                runOnUiThread { statusView.text = "Direct USB authenticated (${ack.optString("device_name")})" }
            } catch (exc: Exception) {
                runOnUiThread { statusView.text = "USB auth failed: ${exc.message}" }
            }
        }
    }

    override fun onDestroy() {
        super.onDestroy()
        nsdClient.stopDiscovery()
        usbTransport.close()
        unregisterReceiver(usbReceiver)
        ioExec.shutdownNow()
    }
}
