package io.movieclaw.android.core.network

import android.app.Application
import io.movieclaw.android.core.designsystem.ImageLoaders
import io.movieclaw.android.core.model.SessionView
import io.movieclaw.android.core.session.LibraryHomeSnapshotStore
import io.movieclaw.android.core.session.SavedAccount
import io.movieclaw.android.core.session.SavedServer
import io.movieclaw.android.core.session.SessionCacheCleaner
import io.movieclaw.android.core.session.SessionPhase
import io.movieclaw.android.core.session.SessionRepository
import io.movieclaw.android.core.session.TokenVault
import java.security.MessageDigest
import java.util.Base64
import java.util.concurrent.CopyOnWriteArrayList
import java.util.concurrent.TimeUnit
import java.util.concurrent.atomic.AtomicBoolean
import kotlinx.coroutines.delay
import kotlinx.coroutines.runBlocking
import kotlinx.serialization.json.Json
import kotlinx.serialization.json.JsonNamingStrategy
import net.i2p.crypto.eddsa.EdDSAEngine
import net.i2p.crypto.eddsa.EdDSAPrivateKey
import net.i2p.crypto.eddsa.KeyPairGenerator
import net.i2p.crypto.eddsa.spec.EdDSANamedCurveTable
import okhttp3.HttpUrl.Companion.toHttpUrl
import okhttp3.Interceptor
import okhttp3.OkHttpClient
import okhttp3.mockwebserver.Dispatcher
import okhttp3.mockwebserver.MockResponse
import okhttp3.mockwebserver.MockWebServer
import okhttp3.mockwebserver.RecordedRequest
import okhttp3.tls.HandshakeCertificates
import okhttp3.tls.HeldCertificate
import org.junit.After
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNotNull
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Before
import org.junit.Test
import org.junit.runner.RunWith
import org.robolectric.RobolectricTestRunner
import org.robolectric.RuntimeEnvironment
import org.robolectric.annotation.Config

/**
 * Issue #1299 端到端回归测试：
 * 最初经内网地址添加的服务器，Wi-Fi 下拿到地址簿并持久化后，进程重启在蜂窝网（含 IPv6-only 无 IPv4 网段）
 * 下冷启动时，必须直接经持久化地址簿选到外网入口、通过 Ed25519 proof 校验并完成会话校验，
 * 不能把请求发往不可达的内网登录地址。
 */
@RunWith(RobolectricTestRunner::class)
@Config(application = Application::class, sdk = [34])
class CellularColdStartRouteTest {

    private val json = Json {
        ignoreUnknownKeys = true
        explicitNulls = false
        coerceInputValues = true
        namingStrategy = JsonNamingStrategy.SnakeCase
        encodeDefaults = true
    }

    private lateinit var hostKeyB64: String
    private lateinit var privateKey: EdDSAPrivateKey

    @Before fun setUp() {
        resetGlobalRoutes()
        val kp = KeyPairGenerator().generateKeyPair()
        privateKey = kp.private as EdDSAPrivateKey
        val pub = kp.public as net.i2p.crypto.eddsa.EdDSAPublicKey
        hostKeyB64 = Base64.getUrlEncoder().withoutPadding().encodeToString(pub.abyte)
    }

    @After fun tearDown() {
        resetGlobalRoutes()
    }

    private fun resetGlobalRoutes() {
        ServerTrust.clear()
        ServerRoutes.provider = null
        ServerRoutes.entry = null
        ServerRoutes.route = ServerRoutes.Route.WAN
        ServerRoutes.alternates = emptyList()
        ServerRoutes.onHardError = null
    }

    private fun signProof(instanceId: String, nonce: String): String {
        val spec = EdDSANamedCurveTable.getByName(EdDSANamedCurveTable.ED_25519)
        val engine = EdDSAEngine(MessageDigest.getInstance(spec.hashAlgorithm))
        engine.initSign(privateKey)
        engine.update("movieclaw-health\n$instanceId\n$nonce".toByteArray(Charsets.UTF_8))
        return Base64.getUrlEncoder().withoutPadding().encodeToString(engine.sign())
    }

    private fun healthResponse(instanceId: String, nonce: String?): MockResponse {
        val proofField = nonce?.let { ""","proof":"${signProof(instanceId, it)}"""" }.orEmpty()
        return MockResponse()
            .setResponseCode(200)
            .setHeader("X-Movieclaw-Spec-Hash", "spec-1299")
            .setBody("""{"status":"ok","instance_id":"$instanceId"$proofField}""")
    }

    private fun addressesResponse(instanceId: String, lanUrl: String, wanUrl: String): MockResponse =
        MockResponse()
            .setResponseCode(200)
            .setHeader("X-Movieclaw-Spec-Hash", "spec-1299")
            .setBody(
                """{"success":true,"code":"OK","data":{"instance_id":"$instanceId","host_key":"$hostKeyB64",""" +
                    """"addresses":[""" +
                    """{"url":"$lanUrl","kind":"lan","source":"learned"},""" +
                    """{"url":"$wanUrl","kind":"wan","source":"configured"}""" +
                    """],"lan_subnets":["192.168.1.0/24"]}}""",
            )

    private fun meResponse(username: String = "alice"): MockResponse =
        MockResponse()
            .setResponseCode(200)
            .setHeader("X-Movieclaw-Spec-Hash", "spec-1299")
            .setBody("""{"success":true,"code":"OK","data":{"username":"$username","role":"admin","nickname":"Alice"}}""")

    private fun buildClient(
        vault: TokenVault,
        certs: HandshakeCertificates? = null,
        extraInterceptor: Interceptor? = null,
    ): OkHttpClient = OkHttpClient.Builder()
        .connectTimeout(2, TimeUnit.SECONDS)
        .readTimeout(2, TimeUnit.SECONDS)
        .apply {
            if (certs != null) sslSocketFactory(certs.sslSocketFactory(), certs.trustManager)
        }
        .addInterceptor(Interceptor { chain ->
            chain.proceed(chain.request().newBuilder().header("X-MovieClaw-Route", ServerRoutes.route.header).build())
        })
        .addInterceptor(authInterceptor(vault))
        .apply {
            if (extraInterceptor != null) addInterceptor(extraInterceptor)
        }
        .build()

    private suspend fun awaitUntil(timeoutMs: Long = 5_000L, condition: () -> Boolean) {
        val deadline = System.currentTimeMillis() + timeoutMs
        while (!condition() && System.currentTimeMillis() < deadline) {
            delay(20)
        }
        assertTrue("等待状态收敛超时", condition())
    }

    @Suppress("UNCHECKED_CAST")
    private fun seedSavedSession(
        repository: SessionRepository,
        vault: TokenVault,
        origin: String,
        username: String,
        token: String,
    ) = runBlocking {
        val memField = TokenVault::class.java.getDeclaredField("mem").apply { isAccessible = true }
        val mem = memField.get(vault) as java.util.concurrent.ConcurrentHashMap<String, String>
        mem["$origin#$username"] = token
        val saved = listOf(
            SavedServer(
                origin = origin,
                accounts = listOf(SavedAccount(username = username, role = "admin", session = SessionView(username = username, role = "admin"))),
                activeAccount = username,
            ),
        )
        kotlin.coroutines.intrinsics.suspendCoroutineUninterceptedOrReturn<Any?> { cont ->
            SessionRepository::class.java.getDeclaredMethod(
                "persistServers",
                List::class.java,
                kotlin.coroutines.Continuation::class.java,
            ).apply { isAccessible = true }.invoke(repository, saved, cont)
        }
    }

    @Test
    fun `LAN 注册的服务器在 IPv6-only 蜂窝冷启动时直接通过持久化地址簿走 HTTPS 外网，不触碰不可达内网`() = runBlocking {
        val context = RuntimeEnvironment.getApplication()
        val lanOrigin = "http://192.168.1.10:3300"
        val instanceId = "inst-ipv6-1299"

        val localhostCert = HeldCertificate.Builder()
            .addSubjectAlternativeName("localhost")
            .addSubjectAlternativeName("127.0.0.1")
            .build()
        val serverCerts = HandshakeCertificates.Builder().heldCertificate(localhostCert).build()
        val clientCerts = HandshakeCertificates.Builder().addTrustedCertificate(localhostCert.certificate).build()

        MockWebServer().use { lanServer ->
            MockWebServer().use { wanServer ->
                wanServer.useHttps(serverCerts.sslSocketFactory(), false)
                lanServer.start()
                wanServer.start()
                val wanOrigin = "https://localhost:${wanServer.port}"

                lanServer.dispatcher = object : Dispatcher() {
                    override fun dispatch(request: RecordedRequest): MockResponse {
                        val path = request.path.orEmpty()
                        return when {
                            path.startsWith("/api/v1/server/addresses") -> addressesResponse(instanceId, lanOrigin, wanOrigin)
                            path.startsWith("/api/v1/health") -> healthResponse(instanceId, request.requestUrl?.queryParameter("nonce"))
                            else -> MockResponse().setResponseCode(404)
                        }
                    }
                }

                val wanRequests = CopyOnWriteArrayList<RecordedRequest>()
                wanServer.dispatcher = object : Dispatcher() {
                    override fun dispatch(request: RecordedRequest): MockResponse {
                        wanRequests += request
                        val path = request.path.orEmpty()
                        return when {
                            path.startsWith("/api/v1/health") -> healthResponse(instanceId, request.requestUrl?.queryParameter("nonce"))
                            path.startsWith("/api/v1/auth/me") -> meResponse("alice")
                            path.startsWith("/api/v1/server/addresses") -> addressesResponse(instanceId, lanOrigin, wanOrigin)
                            else -> MockResponse().setResponseCode(404)
                        }
                    }
                }

                // ── 阶段 1：家里 Wi-Fi 首次经内网登录并拉取地址簿（落盘到 mc_addresses DataStore）──
                val redirectLanToMock = Interceptor { chain ->
                    val req = chain.request()
                    if (req.url.host == "192.168.1.10") {
                        val rewritten = req.url.newBuilder()
                            .scheme("http")
                            .host(lanServer.hostName)
                            .port(lanServer.port)
                            .build()
                        chain.proceed(req.newBuilder().url(rewritten).build())
                    } else {
                        chain.proceed(req)
                    }
                }
                val wifiVault = TokenVault(context).apply { activate(lanOrigin, "alice", "token-1299") }
                val wifiHttp = buildClient(wifiVault, clientCerts, redirectLanToMock)
                val wifiFactory = ApiFactory(json, wifiHttp, wifiHttp, wifiVault, ShareCookieJar())
                val wifiBook = ServerAddressBook(context, wifiFactory).apply {
                    networkSnapshotProvider = { NetSnapshot("wifi", "192.168.1.0/24", vpn = null, cellularOnly = false) }
                    probeClient = OkHttpClient.Builder()
                        .sslSocketFactory(clientCerts.sslSocketFactory(), clientCerts.trustManager)
                        .addInterceptor(redirectLanToMock)
                        .build()
                }
                wifiBook.selectAndApply(lanOrigin)
                awaitUntil { wifiBook.selection.value?.let { it.verified && it.url == lanOrigin } == true }

                // ── 阶段 2：杀掉进程，在 IPv6-only 5G 蜂窝下冷启动（全新实例，内网完全不可达）──
                lanServer.shutdown()
                resetGlobalRoutes()
                wanRequests.clear()

                val lanAttempts = CopyOnWriteArrayList<String>()
                val forbidLan = Interceptor { chain ->
                    val url = chain.request().url
                    if (url.host == "192.168.1.10") {
                        lanAttempts += url.toString()
                        throw java.net.SocketTimeoutException("simulated unreachable LAN on cellular")
                    }
                    chain.proceed(chain.request())
                }

                val coldVault = TokenVault(context)
                val coldHttp = buildClient(coldVault, clientCerts, forbidLan)
                val coldFactory = ApiFactory(json, coldHttp, coldHttp, coldVault, ShareCookieJar())
                val coldBook = ServerAddressBook(context, coldFactory).apply {
                    // 模拟 IPv6-only 5G 蜂窝：无 IPv4 子网、无 VPN
                    networkSnapshotProvider = { NetSnapshot("cell", "nosubnet", vpn = null, cellularOnly = true) }
                    probeClient = OkHttpClient.Builder()
                        .sslSocketFactory(clientCerts.sslSocketFactory(), clientCerts.trustManager)
                        .addInterceptor(forbidLan)
                        .build()
                }
                val cleaner = SessionCacheCleaner(
                    context,
                    ImageLoaders(context, coldVault, coldHttp, ShareCookieJar()),
                    LibraryHomeSnapshotStore(context, json),
                )
                val coldRepo = SessionRepository(
                    context,
                    json,
                    coldVault,
                    coldFactory,
                    coldHttp,
                    cleaner,
                    dagger.Lazy { coldBook },
                )
                seedSavedSession(coldRepo, coldVault, lanOrigin, "alice", "token-1299")

                // 执行真实冷启动 boot()
                coldRepo.boot()

                assertEquals(SessionPhase.READY, coldRepo.ui.value.phase)
                assertFalse("revalidate 应走外网成功，cached 应为 false", coldRepo.ui.value.cached)
                assertEquals("$wanOrigin/api/v1", coldFactory.routedBaseOf(lanOrigin))

                awaitUntil { coldBook.selection.value?.let { it.verified && it.url == wanOrigin } == true }
                awaitUntil { wanRequests.any { it.path?.startsWith("/api/v1/server/addresses") == true } }

                assertTrue("蜂窝冷启动绝不能向内网登录地址发任何请求，实际=$lanAttempts", lanAttempts.isEmpty())

                val meReq = wanRequests.firstOrNull { it.path?.startsWith("/api/v1/auth/me") == true }
                assertNotNull("外网应收到 /api/v1/auth/me", meReq)
                assertEquals("Bearer token-1299", meReq!!.getHeader("Authorization"))
                assertEquals("wan", meReq.getHeader("X-MovieClaw-Route"))

                val healthReq = wanRequests.firstOrNull { it.path?.startsWith("/api/v1/health?nonce=") == true }
                assertNotNull("外网应收到 /api/v1/health?nonce= 探测", healthReq)
                assertNull("匿名健康探测不能带 Bearer", healthReq!!.getHeader("Authorization"))
            }
        }
    }

    @Test
    fun `LAN 注册且外网为 HTTP 时蜂窝冷启动不预选未验地址，但仍跳过内网直接竞速验证外网`() = runBlocking {
        val context = RuntimeEnvironment.getApplication()
        val lanOrigin = "http://192.168.1.20:3300"
        val instanceId = "inst-http-wan"

        MockWebServer().use { lanServer ->
            MockWebServer().use { wanServer ->
                lanServer.start()
                wanServer.start()
                val wanOrigin = "http://localhost:${wanServer.port}"

                lanServer.dispatcher = object : Dispatcher() {
                    override fun dispatch(request: RecordedRequest): MockResponse {
                        val path = request.path.orEmpty()
                        return when {
                            path.startsWith("/api/v1/server/addresses") -> addressesResponse(instanceId, lanOrigin, wanOrigin)
                            path.startsWith("/api/v1/health") -> healthResponse(instanceId, request.requestUrl?.queryParameter("nonce"))
                            else -> MockResponse().setResponseCode(404)
                        }
                    }
                }

                val wanRequests = CopyOnWriteArrayList<RecordedRequest>()
                wanServer.dispatcher = object : Dispatcher() {
                    override fun dispatch(request: RecordedRequest): MockResponse {
                        wanRequests += request
                        val path = request.path.orEmpty()
                        return when {
                            path.startsWith("/api/v1/health") -> healthResponse(instanceId, request.requestUrl?.queryParameter("nonce"))
                            path.startsWith("/api/v1/server/addresses") -> addressesResponse(instanceId, lanOrigin, wanOrigin)
                            path.startsWith("/api/v1/auth/me") -> meResponse("alice")
                            else -> MockResponse().setResponseCode(404)
                        }
                    }
                }

                // 阶段 1：Wi-Fi 拉取并持久化地址簿
                val redirectLan = Interceptor { chain ->
                    val req = chain.request()
                    if (req.url.host == "192.168.1.20") {
                        chain.proceed(
                            req.newBuilder().url(
                                req.url.newBuilder().scheme("http").host(lanServer.hostName).port(lanServer.port).build(),
                            ).build(),
                        )
                    } else {
                        chain.proceed(req)
                    }
                }
                val wifiVault = TokenVault(context).apply { activate(lanOrigin, "alice", "token-http") }
                val wifiHttp = buildClient(wifiVault, extraInterceptor = redirectLan)
                val wifiFactory = ApiFactory(json, wifiHttp, wifiHttp, wifiVault, ShareCookieJar())
                val wifiBook = ServerAddressBook(context, wifiFactory).apply {
                    networkSnapshotProvider = { NetSnapshot("wifi", "192.168.1.0/24", vpn = null, cellularOnly = false) }
                    probeClient = OkHttpClient.Builder().addInterceptor(redirectLan).build()
                }
                wifiBook.selectAndApply(lanOrigin)
                awaitUntil { wifiBook.selection.value?.verified == true }

                // 阶段 2：蜂窝冷启动（全新实例）
                lanServer.shutdown()
                resetGlobalRoutes()
                wanRequests.clear()

                val lanAttempts = CopyOnWriteArrayList<String>()
                val forbidLan = Interceptor { chain ->
                    val url = chain.request().url
                    if (url.host == "192.168.1.20") {
                        lanAttempts += url.toString()
                        throw java.net.SocketTimeoutException("unreachable LAN")
                    }
                    chain.proceed(chain.request())
                }
                val coldVault = TokenVault(context).apply { activate(lanOrigin, "alice", "token-http") }
                val coldHttp = buildClient(coldVault, extraInterceptor = forbidLan)
                val coldFactory = ApiFactory(json, coldHttp, coldHttp, coldVault, ShareCookieJar())
                val coldBook = ServerAddressBook(context, coldFactory).apply {
                    networkSnapshotProvider = { NetSnapshot("cell", "nosubnet", vpn = null, cellularOnly = true) }
                    probeClient = OkHttpClient.Builder().addInterceptor(forbidLan).build()
                }

                // HTTP 外网不应在未验过 proof 时预选
                coldBook.prepareForColdStart(lanOrigin)
                assertNull(coldBook.selection.value)
                assertFalse(ServerTrust.matches("$wanOrigin/api/v1/auth/me".toHttpUrl(), lanOrigin))

                // 启动选路：直接竞速 HTTP 外网，验过 Ed25519 proof 后切换并放行 Bearer
                coldBook.selectAndApply(lanOrigin)
                awaitUntil { coldBook.selection.value?.let { it.verified && it.url == wanOrigin } == true }
                awaitUntil { wanRequests.any { it.path?.startsWith("/api/v1/server/addresses") == true } }

                assertTrue("竞速与刷新都不能触碰不可达内网，实际=$lanAttempts", lanAttempts.isEmpty())
                assertEquals("$wanOrigin/api/v1", coldFactory.routedBaseOf(lanOrigin))
                coldFactory.forOrigin(lanOrigin).me().dataOrThrow()
                val meReq = wanRequests.first { it.path?.startsWith("/api/v1/auth/me") == true }
                assertEquals("Bearer token-http", meReq.getHeader("Authorization"))
            }
        }
    }

    @Test
    fun `首轮冷启动选路全失败后仍保留 activeOrigin，网络恢复触发硬错误回调可自动选通`() = runBlocking {
        val context = RuntimeEnvironment.getApplication()
        val lanOrigin = "http://192.168.1.30:3300"
        val instanceId = "inst-recover"
        val wanHealthy = AtomicBoolean(false)

        MockWebServer().use { wanServer ->
            wanServer.start()
            val wanOrigin = "http://localhost:${wanServer.port}"
            wanServer.dispatcher = object : Dispatcher() {
                override fun dispatch(request: RecordedRequest): MockResponse {
                    val path = request.path.orEmpty()
                    return when {
                        !wanHealthy.get() -> MockResponse().setResponseCode(503)
                        path.startsWith("/api/v1/health") -> healthResponse(instanceId, request.requestUrl?.queryParameter("nonce"))
                        path.startsWith("/api/v1/server/addresses") -> addressesResponse(instanceId, lanOrigin, wanOrigin)
                        else -> MockResponse().setResponseCode(200).setBody("{}")
                    }
                }
            }

            val vault = TokenVault(context).apply { activate(lanOrigin, "alice", "token-rec") }
            val http = buildClient(vault)
            val factory = ApiFactory(json, http, http, vault, ShareCookieJar())
            val book = ServerAddressBook(context, factory).apply {
                networkSnapshotProvider = { NetSnapshot("cell", "nosubnet", vpn = null, cellularOnly = true) }
            }
            // 预置地址簿（模拟冷启动时本地已有缓存但首轮外网暂时 503）
            ServerAddressBook::class.java.getDeclaredField("lastBook").apply { isAccessible = true }
                .set(
                    book,
                    ServerAddressesView(
                        instanceId = instanceId,
                        hostKey = hostKeyB64,
                        addresses = listOf(
                            ServerAddressItem(lanOrigin, "lan", "learned"),
                            ServerAddressItem(wanOrigin, "wan", "configured"),
                        ),
                    ),
                )

            book.selectAndApply(lanOrigin)
            // 等首轮结束（HTTP 外网 503，回落登录地址且 verified=false）
            awaitUntil { book.selection.value?.let { !it.verified && it.url == lanOrigin } == true }

            // 模拟首轮甚至连 selection 都为空的情况，验证 activeOrigin 仍能被硬错误事件唤醒
            val selField = ServerAddressBook::class.java.getDeclaredField("_selection").apply { isAccessible = true }
            @Suppress("UNCHECKED_CAST")
            (selField.get(book) as kotlinx.coroutines.flow.MutableStateFlow<ServerAddressBook.Selection?>).value = null
            val lastHardField = ServerAddressBook::class.java.getDeclaredField("lastHardErrorAt").apply { isAccessible = true }
            lastHardField.setLong(book, -60_000L)

            wanHealthy.set(true)
            ServerRoutes.onHardError?.invoke()

            awaitUntil { book.selection.value?.let { it.verified && it.url == wanOrigin } == true }
        }
    }
}
