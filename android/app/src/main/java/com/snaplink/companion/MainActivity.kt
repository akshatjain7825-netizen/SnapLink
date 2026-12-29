package com.snaplink.companion

import android.Manifest
import android.content.Intent
import android.content.pm.PackageManager
import android.graphics.Bitmap
import android.net.Uri
import android.os.Build
import android.os.Bundle
import androidx.activity.ComponentActivity
import androidx.activity.compose.rememberLauncherForActivityResult
import androidx.activity.compose.setContent
import androidx.activity.enableEdgeToEdge
import androidx.activity.result.PickVisualMediaRequest
import androidx.activity.result.contract.ActivityResultContracts
import androidx.activity.viewModels
import androidx.compose.animation.Crossfade
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.padding
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.rounded.Build
import androidx.compose.material.icons.rounded.History
import androidx.compose.material.icons.rounded.Home
import androidx.compose.material.icons.rounded.Settings
import androidx.compose.material.icons.rounded.SwapVert
import androidx.compose.material3.Icon
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.NavigationBar
import androidx.compose.material3.NavigationBarItem
import androidx.compose.material3.Scaffold
import androidx.compose.material3.SnackbarHost
import androidx.compose.material3.SnackbarHostState
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.collectAsState
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateListOf
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberCoroutineScope
import androidx.compose.runtime.setValue
import androidx.compose.ui.Modifier
import androidx.compose.ui.graphics.vector.ImageVector
import androidx.compose.ui.platform.LocalContext
import androidx.core.content.ContextCompat
import com.snaplink.companion.document.DocumentProcessor
import com.snaplink.companion.ui.SnapLinkViewModel
import com.snaplink.companion.ui.screens.CameraCaptureScreen
import com.snaplink.companion.ui.screens.DocumentScannerScreen
import com.snaplink.companion.ui.screens.HistoryScreen
import com.snaplink.companion.ui.screens.HomeScreen
import com.snaplink.companion.ui.screens.OfflineOcrDialog
import com.snaplink.companion.ui.screens.PdfCreatorScreen
import com.snaplink.companion.ui.screens.PhotoEditorScreen
import com.snaplink.companion.ui.screens.QrScannerScreen
import com.snaplink.companion.ui.screens.SettingsScreen
import com.snaplink.companion.ui.screens.ToolsScreen
import com.snaplink.companion.ui.screens.TransfersScreen
import com.snaplink.companion.ui.theme.SnapLinkTheme
import kotlinx.coroutines.launch

enum class SnapTab(val label: String, val icon: ImageVector) {
    HOME("Home", Icons.Rounded.Home),
    TRANSFERS("Transfers", Icons.Rounded.SwapVert),
    TOOLS("Tools", Icons.Rounded.Build),
    HISTORY("History", Icons.Rounded.History),
    SETTINGS("Settings", Icons.Rounded.Settings),
}

private sealed interface ActiveOverlay {
    data object None : ActiveOverlay
    data class QrScanner(val pairingOnly: Boolean) : ActiveOverlay
    data object Camera : ActiveOverlay
    data class DocScanner(val uri: Uri) : ActiveOverlay
    data class Ocr(val uri: Uri) : ActiveOverlay
    data object PdfCreator : ActiveOverlay
    data class Annotator(val uri: Uri) : ActiveOverlay
}

class MainActivity : ComponentActivity() {
    private val viewModel: SnapLinkViewModel by viewModels()

    override fun onCreate(savedInstanceState: Bundle?) {
        enableEdgeToEdge()
        super.onCreate(savedInstanceState)
        handleShareIntent(intent)
        setContent {
            SnapLinkRoot(viewModel = viewModel)
        }
    }

    override fun onResume() {
        super.onResume()
        viewModel.onForegroundResumed()
    }

    override fun onNewIntent(intent: Intent) {
        super.onNewIntent(intent)
        setIntent(intent)
        handleShareIntent(intent)
    }

    private fun handleShareIntent(intent: Intent?) {
        if (intent == null) return
        when (intent.action) {
            Intent.ACTION_SEND -> {
                val text = intent.getStringExtra(Intent.EXTRA_TEXT)
                if (!text.isNullOrBlank()) {
                    viewModel.sendTextOrLink(text)
                    return
                }
                val stream = if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.TIRAMISU) {
                    intent.getParcelableExtra(Intent.EXTRA_STREAM, Uri::class.java)
                } else {
                    @Suppress("DEPRECATION")
                    intent.getParcelableExtra(Intent.EXTRA_STREAM)
                }
                if (stream != null) {
                    val mime = intent.type.orEmpty()
                    if (mime.startsWith("image/")) viewModel.sendPhotoUri(stream)
                    else viewModel.sendMultipleUris(listOf(stream), kind = "file")
                }
            }
            Intent.ACTION_SEND_MULTIPLE -> {
                val uris = if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.TIRAMISU) {
                    intent.getParcelableArrayListExtra(Intent.EXTRA_STREAM, Uri::class.java)
                } else {
                    @Suppress("DEPRECATION")
                    intent.getParcelableArrayListExtra(Intent.EXTRA_STREAM)
                }
                if (!uris.isNullOrEmpty()) {
                    val kind = if (intent.type?.startsWith("image/") == true) "image" else "file"
                    viewModel.sendMultipleUris(uris, kind = kind)
                }
            }
        }
    }
}

@Composable
private fun SnapLinkRoot(viewModel: SnapLinkViewModel) {
    val context = LocalContext.current
    val scope = rememberCoroutineScope()
    val state by viewModel.uiState.collectAsState()
    val snackbarHostState = remember { SnackbarHostState() }

    var activeTab by remember { mutableStateOf(SnapTab.HOME) }
    var overlay by remember { mutableStateOf<ActiveOverlay>(ActiveOverlay.None) }
    var pendingCameraAction by remember { mutableStateOf<(() -> Unit)?>(null) }
    val pdfPages = remember { mutableStateListOf<Pair<Bitmap, Float>>() }

    val cameraPermissionLauncher = rememberLauncherForActivityResult(ActivityResultContracts.RequestPermission()) { granted ->
        if (granted) {
            pendingCameraAction?.invoke()
        } else {
            viewModel.showBanner("Camera permission is required for capture and QR scanning.")
        }
        pendingCameraAction = null
    }

    fun requireCameraThen(action: () -> Unit) {
        if (ContextCompat.checkSelfPermission(context, Manifest.permission.CAMERA) == PackageManager.PERMISSION_GRANTED) {
            action()
        } else {
            pendingCameraAction = action
            cameraPermissionLauncher.launch(Manifest.permission.CAMERA)
        }
    }

    val galleryPicker = rememberLauncherForActivityResult(ActivityResultContracts.PickMultipleVisualMedia(25)) { uris ->
        if (uris.isNotEmpty()) viewModel.sendMultipleUris(uris, kind = "image")
    }
    val filePicker = rememberLauncherForActivityResult(ActivityResultContracts.OpenMultipleDocuments()) { uris ->
        if (uris.isNotEmpty()) viewModel.sendMultipleUris(uris, kind = "file")
    }
    val scanImagePicker = rememberLauncherForActivityResult(ActivityResultContracts.GetContent()) { uri ->
        if (uri != null) overlay = ActiveOverlay.DocScanner(uri)
    }
    val ocrImagePicker = rememberLauncherForActivityResult(ActivityResultContracts.GetContent()) { uri ->
        if (uri != null) overlay = ActiveOverlay.Ocr(uri)
    }
    val annotateImagePicker = rememberLauncherForActivityResult(ActivityResultContracts.GetContent()) { uri ->
        if (uri != null) overlay = ActiveOverlay.Annotator(uri)
    }
    val pdfImagePicker = rememberLauncherForActivityResult(ActivityResultContracts.PickMultipleVisualMedia(20)) { uris ->
        if (uris.isNotEmpty()) {
            scope.launch {
                uris.forEach { uri ->
                    runCatching { DocumentProcessor.loadBitmap(context, uri, 1600) }
                        .onSuccess { pdfPages.add(it to 0f) }
                }
                overlay = ActiveOverlay.PdfCreator
            }
        }
    }

    LaunchedEffect(state.statusBanner) {
        state.statusBanner?.let { msg ->
            snackbarHostState.showSnackbar(msg)
            viewModel.clearBanner()
        }
    }

    SnapLinkTheme(mode = state.preferences.themeMode) {
        Box(modifier = Modifier.fillMaxSize()) {
            Scaffold(
                containerColor = MaterialTheme.colorScheme.background,
                snackbarHost = { SnackbarHost(snackbarHostState) },
                bottomBar = {
                    if (overlay == ActiveOverlay.None) {
                        NavigationBar(containerColor = MaterialTheme.colorScheme.surface) {
                            SnapTab.entries.forEach { tab ->
                                NavigationBarItem(
                                    selected = activeTab == tab,
                                    onClick = {
                                        activeTab = tab
                                        if (tab == SnapTab.HISTORY) viewModel.refreshHistory()
                                        if (tab == SnapTab.TRANSFERS) viewModel.refreshInboxOffers()
                                    },
                                    icon = { Icon(tab.icon, contentDescription = tab.label) },
                                    label = { Text(tab.label, maxLines = 1) },
                                )
                            }
                        }
                    }
                },
            ) { innerPadding ->
                Box(modifier = Modifier.fillMaxSize().padding(innerPadding)) {
                    Crossfade(targetState = activeTab, label = "tab_crossfade") { tab ->
                        when (tab) {
                            SnapTab.HOME -> HomeScreen(
                                state = state,
                                onConnectQr = { requireCameraThen { overlay = ActiveOverlay.QrScanner(pairingOnly = true) } },
                                onReconnect = { viewModel.verifyActiveConnection() },
                                onSwitchDevice = { viewModel.selectReceiver(it) },
                                onOpenCamera = { requireCameraThen { overlay = ActiveOverlay.Camera } },
                                onPickGallery = { galleryPicker.launch(PickVisualMediaRequest(ActivityResultContracts.PickVisualMedia.ImageOnly)) },
                                onPickFiles = { filePicker.launch(arrayOf("*/*")) },
                                onSendText = { txt, copyClip -> viewModel.sendTextOrLink(txt, copyToClipboard = copyClip) },
                                onReadClipboard = { viewModel.readAndroidClipboardText() },
                                onCopyReceivedText = { txt ->
                                    viewModel.copyToAndroidClipboard(txt)
                                    viewModel.dismissReceivedTextAlert()
                                },
                                onDismissReceivedText = { viewModel.dismissReceivedTextAlert() },
                                onAcceptOffer = { viewModel.acceptInboxOffer(it) },
                                onDeclineOffer = { viewModel.declineInboxOffer(it) },
                                onAcceptAllOffers = { viewModel.acceptAllFileOffers() },
                                onDeclineAllOffers = { viewModel.declineAllFileOffers() },
                                onViewAllTransfers = { activeTab = SnapTab.TRANSFERS },
                            )
                            SnapTab.TRANSFERS -> TransfersScreen(
                                state = state,
                                onCancel = { viewModel.cancelTransfer(it) },
                                onRefreshOffers = { viewModel.refreshInboxOffers() },
                                onAcceptOffer = { viewModel.acceptInboxOffer(it) },
                                onDeclineOffer = { viewModel.declineInboxOffer(it) },
                            )
                            SnapTab.TOOLS -> ToolsScreen(
                                onOpenScanner = { scanImagePicker.launch("image/*") },
                                onOpenOcr = { ocrImagePicker.launch("image/*") },
                                onOpenPdfCreator = { overlay = ActiveOverlay.PdfCreator },
                                onOpenAnnotator = { annotateImagePicker.launch("image/*") },
                                onOpenBarcodeScanner = { requireCameraThen { overlay = ActiveOverlay.QrScanner(pairingOnly = false) } },
                            )
                            SnapTab.HISTORY -> HistoryScreen(
                                state = state,
                                onQuery = { q, k, d -> viewModel.refreshHistory(q, k, d) },
                                onCopyText = { viewModel.copyToAndroidClipboard(it) },
                                onResendText = { viewModel.sendTextOrLink(it, copyToClipboard = true) },
                                onDelete = { viewModel.deleteHistoryEntry(it) },
                            )
                            SnapTab.SETTINGS -> SettingsScreen(
                                state = state,
                                onPairNew = { requireCameraThen { overlay = ActiveOverlay.QrScanner(pairingOnly = true) } },
                                onSelectDevice = { viewModel.selectReceiver(it) },
                                onRenameDevice = { id, newName -> viewModel.renameReceiverDevice(id, newName) },
                                onForgetDevice = { viewModel.forgetReceiver(it) },
                                onUpdatePrefs = { viewModel.updatePreferences(it) },
                                onPushClipboard = { viewModel.pushCurrentClipboardToLaptop() },
                                onManualHostApply = { viewModel.sendManualHostCheck(it) },
                            )
                        }
                    }
                }
            }

            // Full-screen functional overlays
            when (val cur = overlay) {
                ActiveOverlay.None -> Unit
                is ActiveOverlay.QrScanner -> QrScannerScreen(
                    pairingOnly = cur.pairingOnly,
                    isPairing = state.isPairing,
                    pairingError = state.pairingError,
                    onPairingQrScanned = { raw, chosenName ->
                        viewModel.pairFromScannedQr(raw, chosenName) {
                            overlay = ActiveOverlay.None
                            activeTab = SnapTab.HOME
                        }
                    },
                    onCopyCode = { viewModel.copyToAndroidClipboard(it) },
                    onSendCodeToLaptop = { viewModel.sendTextOrLink(it, copyToClipboard = true) },
                    onClose = {
                        viewModel.clearBanner()
                        overlay = ActiveOverlay.None
                    },
                )
                ActiveOverlay.Camera -> CameraCaptureScreen(
                    connectionStatus = state.connectionStatus,
                    autoReturnToCamera = state.preferences.autoReturnToCamera,
                    onOpenGallery = {
                        overlay = ActiveOverlay.None
                        galleryPicker.launch(PickVisualMediaRequest(ActivityResultContracts.PickVisualMedia.ImageOnly))
                    },
                    onSendPhotoFile = { file, edited, cb ->
                        viewModel.sendLocalFile(file, "image/jpeg", kind = "image", edited = edited, onDone = cb)
                    },
                    onClose = { overlay = ActiveOverlay.None },
                )
                is ActiveOverlay.DocScanner -> DocumentScannerScreen(
                    sourceUri = cur.uri,
                    onSendScan = { file -> viewModel.sendLocalFile(file, "image/jpeg", kind = "image", edited = true) },
                    onAddToPdf = { bmp ->
                        pdfPages.add(bmp to 0f)
                        overlay = ActiveOverlay.PdfCreator
                    },
                    onClose = { overlay = ActiveOverlay.None },
                )
                is ActiveOverlay.Ocr -> OfflineOcrDialog(
                    sourceUri = cur.uri,
                    onCopy = { viewModel.copyToAndroidClipboard(it, "OCR Text") },
                    onSendToLaptop = { viewModel.sendTextOrLink(it, copyToClipboard = true) },
                    onClose = { overlay = ActiveOverlay.None },
                )
                ActiveOverlay.PdfCreator -> PdfCreatorScreen(
                    pages = pdfPages.toList(),
                    onPickMoreImages = { pdfImagePicker.launch(PickVisualMediaRequest(ActivityResultContracts.PickVisualMedia.ImageOnly)) },
                    onUpdatePages = { updated ->
                        pdfPages.clear()
                        pdfPages.addAll(updated)
                    },
                    onSendPdf = { file ->
                        viewModel.sendLocalFile(file, "application/pdf", kind = "file")
                        pdfPages.clear()
                    },
                    onClose = { overlay = ActiveOverlay.None },
                )
                is ActiveOverlay.Annotator -> PhotoEditorScreen(
                    sourceUri = cur.uri,
                    allowRetake = false,
                    sendLabel = "Send Edited",
                    onSendFile = { file, edited, cb ->
                        viewModel.sendLocalFile(file, "image/jpeg", kind = "image", edited = edited, onDone = cb)
                    },
                    onClose = { overlay = ActiveOverlay.None },
                )
            }
        }
    }
}
