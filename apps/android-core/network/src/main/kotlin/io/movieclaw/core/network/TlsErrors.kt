package io.movieclaw.core.network

import io.movieclaw.core.i18n.CoreStrings
import java.security.cert.CertPathValidatorException
import java.security.cert.CertificateException
import java.security.cert.CertificateExpiredException
import javax.net.ssl.SSLException
import javax.net.ssl.SSLPeerUnverifiedException

/** 手机与 TV 共用的 TLS 提示；保留 cause 链，优先说明具体的证书问题。 */
fun tlsErrorMessage(host: String?, error: Throwable): String? {
    // OkHttp 多地址重试会把后续失败放进 suppressed，首个失败可能只是拒绝连接。
    val causes = mutableListOf(error)
    var index = 0
    while (index < causes.size) {
        val current = causes[index++]
        for (nested in listOfNotNull(current.cause) + current.suppressed) {
            if (causes.none { it === nested }) causes += nested
        }
    }
    return when {
        causes.any { it is CertificateExpiredException ||
            (it is CertPathValidatorException && it.reason == CertPathValidatorException.BasicReason.EXPIRED) } ->
            if (host != null) CoreStrings.tlsExpiredHost(host) else CoreStrings.tlsExpiredServer()
        // OkHttp 的域名校验失败是 SSLPeerUnverifiedException，并非 SSLHandshakeException。
        causes.any { it is SSLPeerUnverifiedException && it.message?.contains("Hostname", ignoreCase = true) == true } ->
            if (host != null) CoreStrings.tlsHostnameMismatchHost(host) else CoreStrings.tlsHostnameMismatchServer()
        // Android 的 Trust anchor 错误也可能由缺失中间证书引起，不能仅凭它断定是自签名。
        causes.any { it is CertificateException || it is CertPathValidatorException || it is SSLPeerUnverifiedException } ->
            if (host != null) CoreStrings.tlsUntrustedHost(host) else CoreStrings.tlsUntrustedServer()
        causes.any { it is SSLException } ->
            if (host != null) CoreStrings.tlsHandshakeFailedHost(host) else CoreStrings.tlsHandshakeFailedServer()
        else -> null
    }
}
