package io.movieclaw.android.core.network

import io.movieclaw.android.i18n.MobileStrings
import io.movieclaw.core.network.tlsErrorMessage
import java.io.IOException
import kotlinx.serialization.json.Json
import kotlinx.serialization.json.JsonArray
import kotlinx.serialization.json.JsonPrimitive
import kotlinx.serialization.json.jsonObject
import retrofit2.HttpException

private val errorJson = Json { ignoreUnknownKeys = true }

private fun extractServerMessage(e: HttpException): String? = runCatching {
    val raw = e.response()?.errorBody()?.let { body ->
        runCatching { body.source().peek().readUtf8() }.getOrNull() ?: body.string()
    }?.trim().orEmpty()
    if (raw.isEmpty()) return@runCatching null
    val obj = errorJson.parseToJsonElement(raw).jsonObject
    val msg = (obj["message"] as? JsonPrimitive)?.takeIf { it.isString }?.content?.trim()
    if (!msg.isNullOrEmpty()) return@runCatching msg
    when (val detail = obj["detail"]) {
        is JsonPrimitive -> detail.takeIf { it.isString }?.content?.trim()?.takeIf { it.isNotEmpty() }
        is JsonArray -> (detail.firstOrNull()?.jsonObject?.get("msg") as? JsonPrimitive)
            ?.takeIf { it.isString }?.content?.trim()?.takeIf { it.isNotEmpty() }
        else -> null
    }
}.getOrNull()

/** 把异常翻译成面向动作的提示(对齐 iOS APIError 风格) */
fun friendlyMessage(e: Throwable): String = tlsErrorMessage(null, e) ?: when (e) {
    is ApiException -> e.message
    is HttpException -> extractServerMessage(e) ?: when (e.code()) {
        401 -> MobileStrings.coreHttp401()
        403 -> MobileStrings.coreHttp403()
        429 -> MobileStrings.coreHttp429()
        else -> MobileStrings.coreHttpFailed(e.code())
    }
    is IOException -> MobileStrings.coreNetUnreachable()
    else -> e.message ?: MobileStrings.coreUnknownError()
}
