package com.snaplink.companion.discovery

import android.content.Context
import android.net.ConnectivityManager
import android.net.Network
import android.net.nsd.NsdManager
import android.net.nsd.NsdServiceInfo
import com.snaplink.companion.core.DiscoveredReceiver
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow
import java.util.concurrent.ConcurrentHashMap

/**
 * Battery-friendly local receiver discovery using Android NsdManager (_snaplink._tcp.)
 * plus ConnectivityManager callbacks to detect Wi-Fi / hotspot switches immediately.
 * Discovery never grants authorization; identity & TLS pinning are still enforced.
 */
class ReceiverDiscovery(
    context: Context,
    private val onNetworkChanged: () -> Unit = {},
) {
    private val appContext = context.applicationContext
    private val nsdManager = appContext.getSystemService(Context.NSD_SERVICE) as NsdManager
    private val connectivityManager =
        appContext.getSystemService(Context.CONNECTIVITY_SERVICE) as ConnectivityManager

    private val discoveredMap = ConcurrentHashMap<String, DiscoveredReceiver>()
    private val _receivers = MutableStateFlow<List<DiscoveredReceiver>>(emptyList())
    val receivers: StateFlow<List<DiscoveredReceiver>> = _receivers.asStateFlow()

    private var activeListener: NsdManager.DiscoveryListener? = null
    private var networkCallbackRegistered = false

    private val networkCallback = object : ConnectivityManager.NetworkCallback() {
        override fun onAvailable(network: Network) {
            onNetworkChanged()
        }

        override fun onLost(network: Network) {
            onNetworkChanged()
        }
    }

    fun start() {
        stop()
        if (!networkCallbackRegistered) {
            runCatching {
                connectivityManager.registerDefaultNetworkCallback(networkCallback)
                networkCallbackRegistered = true
            }
        }
        val listener = object : NsdManager.DiscoveryListener {
            override fun onDiscoveryStarted(regType: String) = Unit

            override fun onServiceFound(serviceInfo: NsdServiceInfo) {
                if (!serviceInfo.serviceType.contains("_snaplink._tcp")) return
                @Suppress("DEPRECATION")
                nsdManager.resolveService(
                    serviceInfo,
                    object : NsdManager.ResolveListener {
                        override fun onResolveFailed(info: NsdServiceInfo, errorCode: Int) = Unit

                        override fun onServiceResolved(resolved: NsdServiceInfo) {
                            @Suppress("DEPRECATION")
                            val hostAddr = resolved.host?.hostAddress ?: return
                            val attrs = resolved.attributes
                            val isHttps = attrs["https"]?.let { String(it) == "1" } ?: true
                            val instId = attrs["id"]?.let { String(it) } ?: ""
                            val key = instId.ifBlank { "${resolved.serviceName}@$hostAddr:${resolved.port}" }
                            discoveredMap[key] = DiscoveredReceiver(
                                serviceName = resolved.serviceName,
                                host = hostAddr,
                                port = resolved.port,
                                isHttps = isHttps,
                                instanceId = instId,
                            )
                            _receivers.value = discoveredMap.values.toList()
                        }
                    },
                )
            }

            override fun onServiceLost(serviceInfo: NsdServiceInfo) {
                discoveredMap.entries.removeIf { it.value.serviceName == serviceInfo.serviceName }
                _receivers.value = discoveredMap.values.toList()
            }

            override fun onDiscoveryStopped(serviceType: String) = Unit
            override fun onStartDiscoveryFailed(serviceType: String, errorCode: Int) = Unit
            override fun onStopDiscoveryFailed(serviceType: String, errorCode: Int) = Unit
        }
        activeListener = listener
        runCatching {
            nsdManager.discoverServices("_snaplink._tcp.", NsdManager.PROTOCOL_DNS_SD, listener)
        }
    }

    fun refresh() {
        discoveredMap.clear()
        _receivers.value = emptyList()
        start()
    }

    fun stop() {
        val listener = activeListener ?: return
        activeListener = null
        runCatching { nsdManager.stopServiceDiscovery(listener) }
        if (networkCallbackRegistered) {
            runCatching {
                connectivityManager.unregisterNetworkCallback(networkCallback)
            }
            networkCallbackRegistered = false
        }
    }
}
