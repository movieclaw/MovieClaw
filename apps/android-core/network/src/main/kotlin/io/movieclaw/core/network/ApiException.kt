package io.movieclaw.core.network

import io.movieclaw.core.i18n.CoreStrings
import java.io.IOException
import java.io.InterruptedIOException
import java.net.ConnectException
import java.net.NoRouteToHostException
import java.net.SocketException
import java.net.SocketTimeoutException
import java.net.UnknownHostException

/** 服务端明确拒绝了请求（非 2xx）。[code] 是信封里的业务码，如 `AUTHORIZATION_DENIED`。 */
class ApiException @JvmOverloads constructor(
    val status: Int,
    val code: String?,
    message: String,
    val messageKey: String? = null,
) : IOException(message) {
    val isUnauthorized: Boolean get() = status == 401
}

/**
 * 根本没连上服务器（断网、地址错、超时）。文案对齐 Apple 端 `APIClient.networkMessage`：
 * 「发生了什么：该怎么办」，带上是哪台服务器，自托管用户一眼能看出是不是地址填错了。
 */
class UnreachableException(val host: String?, cause: Throwable) : IOException(networkMessage(host, cause), cause) {
    val isTimeout: Boolean get() = cause is SocketTimeoutException || cause is InterruptedIOException

    companion object {
        /** OkHttp 建连超时的消息是「failed to connect to …」/「connect timed out」；读响应超时只写「timeout」/「Read timed out」 */
        private fun Throwable.isConnectTimeout(): Boolean = message?.contains("connect", ignoreCase = true) == true

        fun networkMessage(host: String?, error: Throwable): String {
            return tlsErrorMessage(host, error) ?: when (error) {
                is UnknownHostException -> if (host != null) CoreStrings.networkUnknownHostHost(host) else CoreStrings.networkUnknownHostServer()
                is NoRouteToHostException -> CoreStrings.networkNoRoute()
                is ConnectException -> if (host != null) CoreStrings.networkConnectRefusedHost(host) else CoreStrings.networkConnectRefusedServer()
                // 连上了只是等响应超时（同 Apple 端 .timeout）：不是地址的问题，别叫人去查地址
                is SocketTimeoutException, is InterruptedIOException -> if (error.isConnectTimeout()) {
                    if (host != null) CoreStrings.networkConnectTimeoutHost(host) else CoreStrings.networkConnectTimeoutServer()
                } else {
                    CoreStrings.networkReadTimeout()
                }
                is SocketException -> if (host != null) CoreStrings.networkSocketResetHost(host) else CoreStrings.networkSocketResetServer()
                else -> CoreStrings.networkRequestFailed()
            }
        }
    }
}
