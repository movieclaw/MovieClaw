package io.movieclaw.android.core.network

import io.movieclaw.android.i18n.MobileStrings
import kotlinx.serialization.SerialName
import kotlinx.serialization.Serializable

/** /api/v1 统一响应信封:{success, code, message, data} */
@Serializable
data class McEnvelope<T>(
    val success: Boolean = false,
    val code: String = "",
    val message: String = "",
    val data: T? = null,
    @SerialName("message_key") val messageKey: String? = null,
)

/** 业务码非 OK / 信封缺 data */
class ApiException(
    val code: String,
    override val message: String,
    val httpCode: Int = 0,
    val messageKey: String? = null,
) : Exception(message)

/** 首次部署,服务器未初始化管理员 */
class SetupRequiredException(val origin: String) :
    Exception(MobileStrings.coreNetSetupRequired())

fun <T> McEnvelope<T>.dataOrThrow(): T =
    if (success) {
        data ?: throw ApiException(
            code = code,
            message = message.ifEmpty { MobileStrings.coreNetMissingData() },
            messageKey = messageKey,
        )
    } else {
        throw ApiException(
            code = code.ifEmpty { "FAILED" },
            message = message.ifEmpty { MobileStrings.coreNetRequestFailed() },
            messageKey = messageKey,
        )
    }
