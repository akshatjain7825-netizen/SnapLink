package com.snaplink.companion

import android.content.Context
import android.net.nsd.NsdManager
import android.net.nsd.NsdServiceInfo

/**
 * Discovers SnapLink Windows receivers on LAN via NsdManager (_snaplink._tcp.).
 * Discovery locates endpoints only; TLS certificate + paired credential still govern trust.
 */
class NsdDiscoveryClient(
    context: Context,
    private val onEndpointResolved: (DiscoveredEndpoint) -> Unit,
    private val onStatus: (String) -> Unit,
) {
    data class DiscoveredEndpoint(
        val serviceName: String,
        val host: String,
        val port: Int,
        val isHttps: Boolean,
        val instanceId: String,
    )

    private val nsdManager = context.getSystemService(Context.NSD_SERVICE) as NsdManager
    private var activeListener: NsdManager.DiscoveryListener? = null

    fun startDiscovery() {
        stopDiscovery()
        val listener = object : NsdManager.DiscoveryListener {
            override fun onDiscoveryStarted(regType: String) {
                onStatus("Searching LAN for _snaplink._tcp...")
            }

            override fun onServiceFound(serviceInfo: NsdServiceInfo) {
                if (!serviceInfo.serviceType.contains("_snaplink._tcp")) return
                @Suppress("DEPRECATION")
                nsdManager.resolveService(serviceInfo, object : NsdManager.ResolveListener {
                    override fun onResolveFailed(info: NsdServiceInfo, errorCode: Int) {
                        onStatus("Resolve failed ($errorCode)")
                    }

                    override fun onServiceResolved(resolved: NsdServiceInfo) {
                        @Suppress("DEPRECATION")
                        val hostAddr = resolved.host?.hostAddress ?: return
                        val attrs = resolved.attributes
                        val httpsFlag = attrs["https"]?.let { String(it) == "1" } ?: true
                        val instId = attrs["id"]?.let { String(it) } ?: ""
                        onEndpointResolved(
                            DiscoveredEndpoint(
                                serviceName = resolved.serviceName,
                                host = hostAddr,
                                port = resolved.port,
                                isHttps = httpsFlag,
                                instanceId = instId,
                            )
                        )
                    }
                })
            }

            override fun onServiceLost(serviceInfo: NsdServiceInfo) {
                onStatus("Receiver unavailable on LAN")
            }

            override fun onDiscoveryStopped(serviceType: String) {}
            override fun onStartDiscoveryFailed(serviceType: String, errorCode: Int) {
                onStatus("NSD start failed ($errorCode)")
            }
            override fun onStopDiscoveryFailed(serviceType: String, errorCode: Int) {}
        }
        activeListener = listener
        nsdManager.discoverServices("_snaplink._tcp.", NsdManager.PROTOCOL_DNS_SD, listener)
    }

    fun stopDiscovery() {
        val existing = activeListener ?: return
        activeListener = null
        try {
            nsdManager.stopServiceDiscovery(existing)
        } catch (_: IllegalArgumentException) {
            // Already stopped
        }
    }
}
