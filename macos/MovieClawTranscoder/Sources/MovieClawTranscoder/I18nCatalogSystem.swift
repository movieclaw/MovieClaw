import Foundation

extension I18n {
    // swiftlint:disable cyclomatic_complexity function_body_length
    static func systemEntry(for key: L10nKey) -> LocalizedEntry {
        switch key {
        // AppMain & Headless & Models
        case .headlessStoppedFFmpegUnusable:
            return LocalizedEntry(
                zhHans: "[MovieClaw] Worker 已停止：ffmpeg 不可用\n",
                en: "[MovieClaw] Worker stopped: ffmpeg is unavailable\n",
                de: "[MovieClaw] Worker gestoppt: ffmpeg ist nicht verfügbar\n",
                es: "[MovieClaw] Worker detenido: ffmpeg no está disponible\n"
            )
        case .alertMissingFFmpegTitle:
            return LocalizedEntry(
                zhHans: "未检测到可用的 Jellyfin-ffmpeg",
                en: "No usable Jellyfin-ffmpeg detected",
                de: "Kein verwendbares Jellyfin-ffmpeg gefunden",
                es: "No se detectó un Jellyfin-ffmpeg válido"
            )
        case .alertMissingFFmpegDetail:
            return LocalizedEntry(
                zhHans: "MovieClaw 转码器需要带有 h264_videotoolbox 的 Jellyfin-ffmpeg 才能执行硬件转码。是否从 Jellyfin 官方下载 macOS arm64 版本？",
                en: "MovieClaw Transcoder requires Jellyfin-ffmpeg with h264_videotoolbox for hardware transcoding. Download the official macOS arm64 build from Jellyfin?",
                de: "MovieClaw Transcoder benötigt Jellyfin-ffmpeg mit h264_videotoolbox für die Hardware-Transkodierung. Möchtest du die offizielle macOS-arm64-Version von Jellyfin herunterladen?",
                es: "MovieClaw Transcoder necesita Jellyfin-ffmpeg con h264_videotoolbox para transcodificar por hardware. ¿Descargar la versión oficial macOS arm64 desde Jellyfin?"
            )
        case .alertTranscodingBeforeUpdateTitle:
            return LocalizedEntry(
                zhHans: "当前正在转码",
                en: "Transcoding in progress",
                de: "Transkodierung läuft",
                es: "Transcodificación en curso"
            )
        case .alertTranscodingBeforeUpdateDetail:
            return LocalizedEntry(
                zhHans: "更新前会暂停接收新任务，并等待当前任务完成。是否继续？",
                en: "New jobs will be paused while waiting for current jobs to finish before updating. Continue?",
                de: "Vor dem Update werden keine neuen Aufgaben angenommen und laufende Aufgaben abgewartet. Fortfahren?",
                es: "Antes de actualizar se pausarán las nuevas tareas y se esperará a que terminen las actuales. ¿Continuar?"
            )
        case .alertWaitAndUpdateButton:
            return LocalizedEntry(
                zhHans: "等待并更新",
                en: "Wait and update",
                de: "Warten und aktualisieren",
                es: "Esperar y actualizar"
            )
        case .drainTimeoutError:
            return LocalizedEntry(
                zhHans: "等待当前转码任务完成超时，暂未更新 Jellyfin-ffmpeg",
                en: "Timed out waiting for active transcoding jobs to finish; Jellyfin-ffmpeg was not updated",
                de: "Zeitüberschreitung beim Warten auf laufende Transkodierungen; Jellyfin-ffmpeg wurde nicht aktualisiert",
                es: "Tiempo agotado esperando a que terminaran las tareas actuales; no se actualizó Jellyfin-ffmpeg"
            )
        case .alertKeychainTitle:
            return LocalizedEntry(
                zhHans: "需要存储连接密钥",
                en: "Keychain access needed for connection key",
                de: "Zugriff auf Verbindungsschlüssel erforderlich",
                es: "Se necesita acceso a la clave de conexión"
            )
        case .alertKeychainDetail:
            return LocalizedEntry(
                zhHans: "连接密钥是配对时生成的，用来连接 movieclaw，保存在钥匙串里。点「继续」后输入这台 Mac 的登录密码，选「始终允许」即可。",
                en: "The connection key generated during pairing is stored in your Keychain to connect to movieclaw. Click Continue, enter your Mac login password, and choose \"Always Allow\".",
                de: "Der beim Koppeln erzeugte Verbindungsschlüssel liegt im Schlüsselbund, um eine Verbindung zu movieclaw herzustellen. Klicke auf „Fortfahren“, gib dein Mac-Anmeldepasswort ein und wähle „Immer erlauben“.",
                es: "La clave de conexión generada al emparejar se guarda en el llavero para conectar con movieclaw. Haz clic en «Continuar», introduce la contraseña de inicio de sesión de este Mac y elige «Permitir siempre»."
            )
        case .alertNotNowConnect:
            return LocalizedEntry(
                zhHans: "暂不连接",
                en: "Not now",
                de: "Jetzt nicht",
                es: "Ahora no"
            )
        case .statusCheckingFFmpeg:
            return LocalizedEntry(
                zhHans: "正在检查 ffmpeg 能力",
                en: "Checking ffmpeg capabilities",
                de: "ffmpeg-Fähigkeiten werden geprüft",
                es: "Comprobando capacidades de ffmpeg"
            )
        case .ffmpegVersionChecking:
            return LocalizedEntry(zhHans: "检查中", en: "Checking", de: "Wird geprüft", es: "Comprobando")
        case .connectBeforeMaxJobsError:
            return LocalizedEntry(
                zhHans: "请先连接服务器，再修改并发上限",
                en: "Connect to the server before changing the concurrency limit",
                de: "Verbinde dich zuerst mit dem Server, bevor du das Parallelitätslimit änderst",
                es: "Conéctate primero al servidor antes de cambiar el límite de tareas simultáneas"
            )

        case .configUnpairedError:
            return LocalizedEntry(
                zhHans: "这台 Mac 还没有配对，请在设置里完成配对",
                en: "This Mac is not paired yet. Complete pairing in settings",
                de: "Dieser Mac ist noch nicht gekoppelt. Bitte führe die Kopplung in den Einstellungen durch",
                es: "Este Mac aún no está emparejado. Completa el emparejamiento en ajustes"
            )
        case .configMissingNASURL:
            return LocalizedEntry(
                zhHans: "缺少 --nas-url",
                en: "Missing --nas-url",
                de: "--nas-url fehlt",
                es: "Falta --nas-url"
            )
        case .cliUsage:
            return LocalizedEntry(
                zhHans: """
                MovieClawTranscoder

                菜单栏 App：直接打开 MovieClawTranscoder.app，在设置里填 movieclaw 地址，
                按提示到网页「设置 → 设备」批准配对即可，不需要手工填任何令牌。

                无界面模式（无人值守部署；令牌请在网页「设置 → 设备」创建）：
                  movieclaw-transcoder --headless --nas-url https://nas.example.com --token <token>
                                       [--ffmpeg /opt/homebrew/bin/jellyfin-ffmpeg]
                                       [--worker-id macmini-m1] [--max-jobs 1]

                Headless 模式只接受上述命令行参数，不读取环境变量。
                """,
                en: """
                MovieClawTranscoder

                Menu bar app: Open MovieClawTranscoder.app, enter your movieclaw address in settings,
                and approve pairing under "Settings -> Devices" on the web. No manual token entry needed.

                Headless mode (unattended deployment; create a token under "Settings -> Devices" on the web):
                  movieclaw-transcoder --headless --nas-url https://nas.example.com --token <token>
                                       [--ffmpeg /opt/homebrew/bin/jellyfin-ffmpeg]
                                       [--worker-id macmini-m1] [--max-jobs 1]

                Headless mode only accepts the command-line arguments above and does not read environment variables.
                """,
                de: """
                MovieClawTranscoder

                Menüleisten-App: Öffne MovieClawTranscoder.app, gib in den Einstellungen die movieclaw-Adresse ein
                und gib die Kopplung im Web unter „Einstellungen -> Geräte“ frei – kein manuelles Token nötig.

                Headless-Modus (unbeaufsichtigter Betrieb; Token im Web unter „Einstellungen -> Geräte“ erstellen):
                  movieclaw-transcoder --headless --nas-url https://nas.example.com --token <token>
                                       [--ffmpeg /opt/homebrew/bin/jellyfin-ffmpeg]
                                       [--worker-id macmini-m1] [--max-jobs 1]

                Der Headless-Modus akzeptiert nur die obigen Befehlszeilenparameter und liest keine Umgebungsvariablen.
                """,
                es: """
                MovieClawTranscoder

                App de barra de menús: Abre MovieClawTranscoder.app, introduce la dirección de movieclaw en ajustes
                y aprueba el emparejamiento en «Ajustes -> Dispositivos» en la web, sin introducir ningún token a mano.

                Modo sin interfaz (despliegue desatendido; crea un token en «Ajustes -> Dispositivos» en la web):
                  movieclaw-transcoder --headless --nas-url https://nas.example.com --token <token>
                                       [--ffmpeg /opt/homebrew/bin/jellyfin-ffmpeg]
                                       [--worker-id macmini-m1] [--max-jobs 1]

                El modo headless solo acepta los argumentos anteriores y no lee variables de entorno.
                """
            )
        case .configInvalidWorkerID:
            return LocalizedEntry(
                zhHans: "Worker 名称只能包含字母、数字、下划线、点、冒号和短横线",
                en: "Worker name can only contain letters, digits, underscores, dots, colons, and hyphens",
                de: "Der Worker-Name darf nur Buchstaben, Ziffern, Unterstriche, Punkte, Doppelpunkte und Bindestriche enthalten",
                es: "El nombre del Worker solo puede contener letras, números, guiones bajos, puntos, dos puntos y guiones"
            )
        case .configEmptyFFmpegPath:
            return LocalizedEntry(
                zhHans: "Jellyfin-ffmpeg 路径不能为空",
                en: "Jellyfin-ffmpeg path cannot be empty",
                de: "Der Pfad zu Jellyfin-ffmpeg darf nicht leer sein",
                es: "La ruta de Jellyfin-ffmpeg no puede estar vacía"
            )
        case .configInvalidNASURL:
            return LocalizedEntry(
                zhHans: "NAS 地址必须是带主机名的 HTTP 或 HTTPS 地址",
                en: "NAS address must be an HTTP or HTTPS URL with a hostname",
                de: "Die NAS-Adresse muss eine HTTP- oder HTTPS-URL mit Hostnamen sein",
                es: "La dirección del NAS debe ser una URL HTTP o HTTPS con nombre de host"
            )
        case .configNASURLForbiddenComponents:
            return LocalizedEntry(
                zhHans: "NAS 地址不能包含用户名、密码、查询参数或片段",
                en: "NAS address cannot include a username, password, query string, or fragment",
                de: "Die NAS-Adresse darf keinen Benutzernamen, kein Passwort, keine Abfrageparameter und kein Fragment enthalten",
                es: "La dirección del NAS no puede incluir usuario, contraseña, parámetros de consulta ni fragmentos"
            )

        case .modelStateUnconfigured:
            return LocalizedEntry(zhHans: "未配置", en: "Unconfigured", de: "Nicht konfiguriert", es: "Sin configurar")
        case .modelStateStarting:
            return LocalizedEntry(zhHans: "启动中", en: "Starting", de: "Startet", es: "Iniciando")
        case .modelStateConnecting:
            return LocalizedEntry(zhHans: "连接中", en: "Connecting", de: "Verbindet", es: "Conectando")
        case .modelStateReady:
            return LocalizedEntry(zhHans: "已连接", en: "Connected", de: "Verbunden", es: "Conectado")
        case .modelStateBusy:
            return LocalizedEntry(zhHans: "转码中", en: "Transcoding", de: "Transkodiert", es: "Transcodificando")
        case .modelStatePaused:
            return LocalizedEntry(zhHans: "已暂停", en: "Paused", de: "Pausiert", es: "En pausa")
        case .modelStateDraining:
            return LocalizedEntry(zhHans: "排空中", en: "Draining", de: "Läuft aus", es: "Vaciando cola")
        case .modelStateReconnecting:
            return LocalizedEntry(zhHans: "等待重连", en: "Reconnecting", de: "Wartet auf Verbindung", es: "Esperando reconexión")
        case .modelStateStopped:
            return LocalizedEntry(zhHans: "已停止", en: "Stopped", de: "Gestoppt", es: "Detenido")
        case .modelStateError:
            return LocalizedEntry(zhHans: "错误", en: "Error", de: "Fehler", es: "Error")

        case .ffmpegMenuDownload:
            return LocalizedEntry(
                zhHans: "下载 Jellyfin-ffmpeg",
                en: "Download Jellyfin-ffmpeg",
                de: "Jellyfin-ffmpeg herunterladen",
                es: "Descargar Jellyfin-ffmpeg"
            )
        case .ffmpegMenuUpdate:
            return LocalizedEntry(
                zhHans: "更新 Jellyfin-ffmpeg",
                en: "Update Jellyfin-ffmpeg",
                de: "Jellyfin-ffmpeg aktualisieren",
                es: "Actualizar Jellyfin-ffmpeg"
            )
        case .ffmpegMenuProcessing:
            return LocalizedEntry(
                zhHans: "正在处理 Jellyfin-ffmpeg…",
                en: "Processing Jellyfin-ffmpeg…",
                de: "Jellyfin-ffmpeg wird verarbeitet …",
                es: "Procesando Jellyfin-ffmpeg…"
            )
        case .ffmpegMenuRetryUpdate:
            return LocalizedEntry(
                zhHans: "重试更新 Jellyfin-ffmpeg",
                en: "Retry updating Jellyfin-ffmpeg",
                de: "Aktualisierung von Jellyfin-ffmpeg erneut versuchen",
                es: "Reintentar actualización de Jellyfin-ffmpeg"
            )
        case .ffmpegMenuRetryDownload:
            return LocalizedEntry(
                zhHans: "重试下载 Jellyfin-ffmpeg",
                en: "Retry downloading Jellyfin-ffmpeg",
                de: "Download von Jellyfin-ffmpeg erneut versuchen",
                es: "Reintentar descarga de Jellyfin-ffmpeg"
            )

        // Keychain & LoginItem & Pairing
        case .keychainLabel:
            return LocalizedEntry(
                zhHans: "MovieClaw 转码器连接密钥",
                en: "MovieClaw Transcoder Connection Key",
                de: "MovieClaw Transcoder-Verbindungsschlüssel",
                es: "Clave de conexión de MovieClaw Transcoder"
            )
        case .keychainKind:
            return LocalizedEntry(
                zhHans: "连接密钥",
                en: "Connection key",
                de: "Verbindungsschlüssel",
                es: "Clave de conexión"
            )
        case .keychainComment:
            return LocalizedEntry(
                zhHans: "配对时生成，用来连接 movieclaw。不是你的密码；要停用，在 movieclaw 网页「设置 → 设备」里吊销。",
                en: "Generated during pairing to connect to movieclaw. Not your password; revoke under \"Settings -> Devices\" on the movieclaw web app.",
                de: "Beim Koppeln erzeugt, um mit movieclaw zu verbinden. Nicht dein Passwort; zum Deaktivieren im movieclaw-Web unter „Einstellungen -> Geräte“ widerrufen.",
                es: "Generada al emparejar para conectar con movieclaw. No es tu contraseña; para desactivarla, revócala en «Ajustes -> Dispositivos» en la web de movieclaw."
            )
        case .keychainInvalidTokenFormat:
            return LocalizedEntry(
                zhHans: "Keychain 中的 Worker Token 格式无效",
                en: "Invalid Worker Token format in Keychain",
                de: "Ungültiges Worker-Token-Format im Schlüsselbund",
                es: "Formato de token de Worker no válido en el llavero"
            )
        case .keychainHint:
            return LocalizedEntry(
                zhHans: "如果系统弹窗问过钥匙串密码，请选「始终允许」。本 App 未用 Developer ID 签名时，每次装了新版本都会再问一次，这是系统的机制",
                en: "If macOS prompts for your Keychain password, choose \"Always Allow\". When the app is not signed with a Developer ID, macOS asks again after each app update by design",
                de: "Wenn macOS nach deinem Schlüsselbund-Passwort fragt, wähle „Immer erlauben“. Solange die App nicht mit einer Developer ID signiert ist, fragt macOS nach jedem Update erneut nach",
                es: "Si macOS solicita la contraseña del llavero, elige «Permitir siempre». Cuando la app no está firmada con Developer ID, el sistema vuelve a preguntar tras cada actualización"
            )
        case .loginItemMissingExecutable:
            return LocalizedEntry(
                zhHans: "找不到 App 的可执行文件路径",
                en: "Could not locate the app executable path",
                de: "Der Pfad zur ausführbaren App-Datei wurde nicht gefunden",
                es: "No se encontró la ruta del ejecutable de la aplicación"
            )
        case .loginItemTransientLocation:
            return LocalizedEntry(
                zhHans: "当前正从临时或只读位置运行，请先将 App 移入「应用程序」文件夹后再开启开机自启动",
                en: "The app is running from a temporary or read-only location. Move it to Applications before enabling Launch at Login",
                de: "Die App läuft von einem temporären oder schreibgeschützten Ort. Verschiebe sie zuerst in „Programme“, bevor du „Bei der Anmeldung starten“ aktivierst",
                es: "La app se está ejecutando desde una ubicación temporal o de solo lectura. Muévela a Aplicaciones antes de activar el inicio automático"
            )

        case .pairingHealthNotJSON:
            return LocalizedEntry(
                zhHans: "健康检查返回的不是 JSON 对象",
                en: "Health check did not return a JSON object",
                de: "Die Gesundheitsprüfung hat kein JSON-Objekt zurückgegeben",
                es: "La comprobación de estado no devolvió un objeto JSON"
            )
        case .pairingDefaultServiceName:
            return LocalizedEntry(zhHans: "服务", en: "Service", de: "Dienst", es: "Servicio")
        case .pairingMissingGrantFields:
            return LocalizedEntry(
                zhHans: "配对回执缺少必要字段",
                en: "Pairing response is missing required fields",
                de: "Der Kopplungsantwort fehlen erforderliche Felder",
                es: "Faltan campos obligatorios en la respuesta de emparejamiento"
            )
        case .pairingNonHTTPResponse:
            return LocalizedEntry(
                zhHans: "非 HTTP 响应",
                en: "Non-HTTP response",
                de: "Keine HTTP-Antwort",
                es: "Respuesta no HTTP"
            )
        case .pairingMissingToken:
            return LocalizedEntry(
                zhHans: "兑换成功但没有令牌",
                en: "Pairing succeeded without returning a token",
                de: "Kopplung erfolgreich, aber kein Token erhalten",
                es: "El canje tuvo éxito pero no devolvió ningún token"
            )
        case .pairingFinishedFallback:
            return LocalizedEntry(
                zhHans: "配对已结束，请重新发起",
                en: "Pairing has ended. Please start again",
                de: "Die Kopplung ist beendet. Bitte erneut starten",
                es: "El emparejamiento ha finalizado. Vuelve a iniciarlo"
            )
        case .pairingInvalidEnvelope:
            return LocalizedEntry(
                zhHans: "响应不是 movieclaw 的标准信封",
                en: "Response is not a standard movieclaw API envelope",
                de: "Die Antwort hat kein gültiges movieclaw-Antwortformat",
                es: "La respuesta no tiene el formato estándar de movieclaw"
            )

        // CapabilityProbe & JobExecution & CoreSupervisor & WorkerClient
        case .probeMissingVideoToolbox:
            return LocalizedEntry(
                zhHans: "当前 ffmpeg 没有 h264_videotoolbox，不能把它登记为硬件转码 Worker",
                en: "The selected ffmpeg lacks h264_videotoolbox and cannot be registered as a hardware transcoding worker",
                de: "Dem gewählten ffmpeg fehlt h264_videotoolbox; es kann nicht als Hardware-Transkodierungs-Worker registriert werden",
                es: "El ffmpeg actual no incluye h264_videotoolbox y no puede registrarse como Worker de transcodificación por hardware"
            )
        case .jobCancelledBeforeStart:
            return LocalizedEntry(
                zhHans: "任务在 ffmpeg 启动前已取消",
                en: "Job was cancelled before ffmpeg launched",
                de: "Aufgabe wurde vor dem Start von ffmpeg abgebrochen",
                es: "La tarea se canceló antes de iniciar ffmpeg"
            )

        case .coreUnexpectedExit:
            return LocalizedEntry(
                zhHans: "意外退出",
                en: "exited unexpectedly",
                de: "unerwartet beendet",
                es: "salida inesperada"
            )
        case .coreInvalidConfigProblem:
            return LocalizedEntry(
                zhHans: "转码内核认为配置无效，请在设置里检查 NAS 地址和名称",
                en: "The transcoding core rejected the configuration. Check the NAS address and name in settings",
                de: "Der Transkodierungskern hat die Konfiguration abgelehnt. Bitte prüfe NAS-Adresse und Namen in den Einstellungen",
                es: "El núcleo de transcodificación consideró no válida la configuración. Revisa la dirección del NAS y el nombre en ajustes"
            )
        case .coreFFmpegUnusableProblem:
            return LocalizedEntry(
                zhHans: "ffmpeg 不可用，转码内核已停止",
                en: "ffmpeg is unavailable; the transcoding core has stopped",
                de: "ffmpeg ist nicht verfügbar; der Transkodierungskern wurde gestoppt",
                es: "ffmpeg no está disponible; el núcleo de transcodificación se ha detenido"
            )

        case .workerStarting:
            return LocalizedEntry(
                zhHans: "Worker 正在启动",
                en: "Worker is starting",
                de: "Worker startet",
                es: "Iniciando Worker"
            )
        case .workerConnectingNAS:
            return LocalizedEntry(
                zhHans: "正在连接 NAS",
                en: "Connecting to NAS",
                de: "Verbindung zum NAS wird hergestellt",
                es: "Conectando con el NAS"
            )
        case .workerStopped:
            return LocalizedEntry(
                zhHans: "Worker 已停止",
                en: "Worker stopped",
                de: "Worker gestoppt",
                es: "Worker detenido"
            )
        case .workerControlNoResponse:
            return LocalizedEntry(
                zhHans: "NAS 控制连接无响应，稍后自动重连",
                en: "NAS control connection stopped responding; reconnecting automatically",
                de: "NAS-Steuerverbindung reagiert nicht; automatische Neuverbindung folgt",
                es: "La conexión de control del NAS no responde; se reconectará automáticamente"
            )
        case .workerPausingNewJobs:
            return LocalizedEntry(
                zhHans: "暂停接收新任务",
                en: "Paused accepting new jobs",
                de: "Annahme neuer Aufgaben pausiert",
                es: "Recepción de nuevas tareas en pausa"
            )
        case .workerResumingNewJobs:
            return LocalizedEntry(
                zhHans: "恢复接收新任务",
                en: "Resumed accepting new jobs",
                de: "Annahme neuer Aufgaben fortgesetzt",
                es: "Recepción de nuevas tareas reanudada"
            )
        case .workerInvalidScheme:
            return LocalizedEntry(
                zhHans: "NAS 地址协议无效，仅支持 HTTP 或 HTTPS",
                en: "Invalid NAS URL scheme; only HTTP and HTTPS are supported",
                de: "Ungültiges NAS-Adressprotokoll; nur HTTP oder HTTPS werden unterstützt",
                es: "Protocolo de dirección NAS no válido; solo se admite HTTP o HTTPS"
            )
        case .workerNetworkUnavailable:
            return LocalizedEntry(
                zhHans: "当前无法访问 NAS 网络，请检查网络连接及 macOS 本地网络权限，稍后自动重连",
                en: "Cannot reach the NAS network. Check your network connection and macOS Local Network permission; reconnecting automatically",
                de: "Das NAS-Netzwerk ist derzeit nicht erreichbar. Prüfe die Netzwerkverbindung und die macOS-Berechtigung „Lokales Netzwerk“; automatische Neuverbindung folgt",
                es: "No se puede acceder a la red del NAS. Revisa tu conexión y el permiso de red local de macOS; se reconectará automáticamente"
            )
        case .workerCannotConnectNAS:
            return LocalizedEntry(
                zhHans: "暂时无法连接 NAS，请检查地址和服务状态，稍后自动重连",
                en: "Unable to connect to NAS right now. Check the address and server status; reconnecting automatically",
                de: "NAS ist derzeit nicht erreichbar. Prüfe Adresse und Dienststatus; automatische Neuverbindung folgt",
                es: "No se puede conectar con el NAS en este momento. Comprueba la dirección y el estado del servicio; se reconectará automáticamente"
            )
        case .workerConnectTimeout:
            return LocalizedEntry(
                zhHans: "NAS 连接超时，稍后自动重连",
                en: "NAS connection timed out; reconnecting automatically",
                de: "Zeitüberschreitung bei der NAS-Verbindung; automatische Neuverbindung folgt",
                es: "Tiempo de conexión con el NAS agotado; se reconectará automáticamente"
            )
        case .workerControlInterrupted:
            return LocalizedEntry(
                zhHans: "NAS 控制连接已中断，稍后自动重连",
                en: "NAS control connection was interrupted; reconnecting automatically",
                de: "NAS-Steuerverbindung wurde unterbrochen; automatische Neuverbindung folgt",
                es: "La conexión de control con el NAS se interrumpió; se reconectará automáticamente"
            )
        case .workerHandshake403:
            return LocalizedEntry(
                zhHans: "NAS 拒绝了连接（HTTP 403）：请确认网页「应用 → 远程转码」已经打开；已经打开的话，说明这台 Mac 的授权已失效，请在网页「设置 → 设备」重新配对",
                en: "NAS rejected the connection (HTTP 403): make sure \"Apps -> Remote transcoding\" is enabled on the web; if it is already enabled, this Mac's authorization has expired — pair again under \"Settings -> Devices\"",
                de: "NAS hat die Verbindung abgelehnt (HTTP 403): Prüfe, ob im Web unter „Apps -> Ferntranskodierung“ der Schalter aktiviert ist; falls ja, ist die Autorisierung dieses Mac abgelaufen – kopple ihn unter „Einstellungen -> Geräte“ erneut",
                es: "El NAS rechazó la conexión (HTTP 403): comprueba que «Aplicaciones -> Transcodificación remota» esté activado en la web; si ya lo está, la autorización de este Mac ha caducado y debes volver a emparejarlo en «Ajustes -> Dispositivos»"
            )
        case .workerHandshake404:
            return LocalizedEntry(
                zhHans: "NAS 上找不到远程转码接口（HTTP 404）：地址可能填错了，或 movieclaw 版本太旧",
                en: "Remote transcoding endpoint not found on NAS (HTTP 404): the address may be wrong, or movieclaw is outdated",
                de: "Ferntranskodierungs-Schnittstelle auf dem NAS nicht gefunden (HTTP 404): Die Adresse ist möglicherweise falsch oder movieclaw ist veraltet",
                es: "No se encontró la interfaz de transcodificación remota en el NAS (HTTP 404): puede que la dirección sea incorrecta o que la versión de movieclaw sea demasiado antigua"
            )
        case .workerAuthRejectedStatus:
            return LocalizedEntry(
                zhHans: "凭证无效或已被吊销，请在网页「设置 → 设备」重新配对",
                en: "Credential is invalid or has been revoked. Pair again under \"Settings -> Devices\" on the web",
                de: "Zugangsdaten sind ungültig oder wurden widerrufen. Bitte im Web unter „Einstellungen -> Geräte“ erneut koppeln",
                es: "La credencial no es válida o fue revocada. Vuelve a emparejar en «Ajustes -> Dispositivos» en la web"
            )
        case .workerRemoteDisabledStatus:
            return LocalizedEntry(
                zhHans: "服务端尚未启用远程转码，请在网页「应用 → 远程转码」打开开关并确认地址",
                en: "Remote transcoding is not enabled on the server. Turn it on under \"Apps -> Remote transcoding\" on the web",
                de: "Ferntranskodierung ist auf dem Server noch nicht aktiviert. Bitte im Web unter „Apps -> Ferntranskodierung“ einschalten",
                es: "La transcodificación remota aún no está habilitada en el servidor. Actívala en «Aplicaciones -> Transcodificación remota» en la web"
            )
        case .workerProtocolMismatchStatus:
            return LocalizedEntry(
                zhHans: "Worker 协议版本与服务端不一致，请把 Worker 与服务端更新到同一版本",
                en: "Worker protocol version does not match the server. Update both MovieClaw Transcoder and the server to matching versions",
                de: "Die Protokollversion des Workers stimmt nicht mit dem Server überein. Bitte aktualisiere MovieClaw Transcoder und den Server auf dieselbe Version",
                es: "La versión de protocolo del Worker no coincide con la del servidor. Actualiza MovieClaw Transcoder y el servidor a la misma versión"
            )
        case .workerConnectedNAS:
            return LocalizedEntry(
                zhHans: "Worker 已连接到 NAS",
                en: "Worker connected to NAS",
                de: "Worker mit NAS verbunden",
                es: "Worker conectado al NAS"
            )
        case .workerConcurrencySynced:
            return LocalizedEntry(
                zhHans: "并发上限已同步",
                en: "Concurrency limit synced",
                de: "Parallelitätslimit synchronisiert",
                es: "Límite de concurrencia sincronizado"
            )
        case .workerConcurrencyNotSaved:
            return LocalizedEntry(
                zhHans: "并发设置未保存",
                en: "Concurrency setting was not saved",
                de: "Parallelitätseinstellung wurde nicht gespeichert",
                es: "No se guardó el ajuste de concurrencia"
            )
        case .workerJobStopped:
            return LocalizedEntry(zhHans: "任务已停止", en: "Job stopped", de: "Aufgabe gestoppt", es: "Tarea detenida")
        case .workerJobPaused:
            return LocalizedEntry(zhHans: "任务已暂停", en: "Job paused", de: "Aufgabe pausiert", es: "Tarea en pausa")
        case .workerJobResumed:
            return LocalizedEntry(zhHans: "任务已恢复", en: "Job resumed", de: "Aufgabe fortgesetzt", es: "Tarea reanudada")
        case .workerPlaybackUpdated:
            return LocalizedEntry(
                zhHans: "播放位置更新",
                en: "Playback position updated",
                de: "Wiedergabeposition aktualisiert",
                es: "Posición de reproducción actualizada"
            )
        case .workerJobMissingArgs:
            return LocalizedEntry(
                zhHans: "任务缺少 job_id 或 ffmpeg_args",
                en: "Job is missing job_id or ffmpeg_args",
                de: "Der Aufgabe fehlen job_id oder ffmpeg_args",
                es: "Falta job_id o ffmpeg_args en la tarea"
            )
        case .workerDrainingReject:
            return LocalizedEntry(
                zhHans: "Worker 正在排空，不接受新任务",
                en: "Worker is draining and not accepting new jobs",
                de: "Worker nimmt derzeit keine neuen Aufgaben an",
                es: "El Worker está vaciando la cola y no acepta nuevas tareas"
            )
        case .workerMaxJobsFull:
            return LocalizedEntry(
                zhHans: "Worker 并发已满",
                en: "Worker concurrency limit reached",
                de: "Parallelitätslimit des Workers erreicht",
                es: "Límite de tareas simultáneas alcanzado"
            )
        case .workerJobAccepted:
            return LocalizedEntry(zhHans: "任务已接收", en: "Job accepted", de: "Aufgabe angenommen", es: "Tarea aceptada")
        case .workerSleepReason:
            return LocalizedEntry(
                zhHans: "MovieClaw 正在转码，播放器在等分片",
                en: "MovieClaw is transcoding video segments for active playback",
                de: "MovieClaw transkodiert Videosegmente für eine aktive Wiedergabe",
                es: "MovieClaw está transcodificando segmentos de vídeo para la reproducción activa"
            )
        case .workerJobTranscoding:
            return LocalizedEntry(zhHans: "任务转码中", en: "Transcoding job", de: "Aufgabe wird transkodiert", es: "Transcodificando tarea")
        case .workerFFmpegFailed:
            return LocalizedEntry(
                zhHans: "ffmpeg 转码失败",
                en: "ffmpeg transcoding failed",
                de: "ffmpeg-Transkodierung fehlgeschlagen",
                es: "Falló la transcodificación con ffmpeg"
            )
        case .workerJobFinished:
            return LocalizedEntry(zhHans: "任务完成", en: "Job completed", de: "Aufgabe abgeschlossen", es: "Tarea completada")
        case .workerJobFailed:
            return LocalizedEntry(zhHans: "任务失败", en: "Job failed", de: "Aufgabe fehlgeschlagen", es: "Tarea fallida")
        case .workerResumedJobs:
            return LocalizedEntry(zhHans: "恢复接单", en: "Resumed accepting jobs", de: "Annahme fortgesetzt", es: "Recepción reanudada")
        case .workerSocketNotConnected:
            return LocalizedEntry(
                zhHans: "WebSocket 尚未连接或消息格式无效",
                en: "WebSocket is not connected or message format is invalid",
                de: "WebSocket ist nicht verbunden oder das Nachrichtenformat ist ungültig",
                es: "El WebSocket no está conectado o el formato del mensaje no es válido"
            )
        case .workerCannotEncodeControl:
            return LocalizedEntry(
                zhHans: "无法编码控制消息",
                en: "Could not encode control message",
                de: "Steuernachricht konnte nicht kodiert werden",
                es: "No se pudo codificar el mensaje de control"
            )

        // FFmpegInstaller & FFmpegReleaseClient
        case .ffmpegArchiveInvalidSize:
            return LocalizedEntry(
                zhHans: "Jellyfin-ffmpeg 下载包大小异常",
                en: "Jellyfin-ffmpeg archive size is invalid",
                de: "Ungültige Archivgröße des Jellyfin-ffmpeg-Downloads",
                es: "El tamaño del paquete descargado de Jellyfin-ffmpeg no es válido"
            )
        case .ffmpegArchiveSizeMismatch:
            return LocalizedEntry(
                zhHans: "Jellyfin-ffmpeg 下载包大小校验失败",
                en: "Jellyfin-ffmpeg archive size verification failed",
                de: "Größenprüfung des Jellyfin-ffmpeg-Archivs fehlgeschlagen",
                es: "Falló la verificación del tamaño del paquete de Jellyfin-ffmpeg"
            )
        case .ffmpegArchiveSHA256Mismatch:
            return LocalizedEntry(
                zhHans: "Jellyfin-ffmpeg SHA-256 校验失败，已拒绝安装",
                en: "Jellyfin-ffmpeg SHA-256 verification failed; installation refused",
                de: "SHA-256-Prüfung für Jellyfin-ffmpeg fehlgeschlagen; Installation abgelehnt",
                es: "Falló la verificación SHA-256 de Jellyfin-ffmpeg; instalación rechazada"
            )
        case .ffmpegUnsafeVersion:
            return LocalizedEntry(
                zhHans: "Jellyfin-ffmpeg 版本号包含不安全字符",
                en: "Jellyfin-ffmpeg version string contains unsafe characters",
                de: "Die Versionsnummer von Jellyfin-ffmpeg enthält unsichere Zeichen",
                es: "La versión de Jellyfin-ffmpeg contiene caracteres no seguros"
            )
        case .ffmpegPathEscapedStaging:
            return LocalizedEntry(
                zhHans: "Jellyfin-ffmpeg 安装路径越过了临时目录",
                en: "Jellyfin-ffmpeg install path escaped the staging directory",
                de: "Der Installationspfad von Jellyfin-ffmpeg verlässt das temporäre Verzeichnis",
                es: "La ruta de instalación de Jellyfin-ffmpeg salió del directorio temporal"
            )
        case .ffmpegInstalledNotExecutable:
            return LocalizedEntry(
                zhHans: "安装后的 Jellyfin-ffmpeg 不可执行",
                en: "Installed Jellyfin-ffmpeg binary is not executable",
                de: "Das installierte Jellyfin-ffmpeg ist nicht ausführbar",
                es: "El ejecutable instalado de Jellyfin-ffmpeg no tiene permisos de ejecución"
            )
        case .ffmpegCannotReadArchiveSize:
            return LocalizedEntry(
                zhHans: "无法读取 Jellyfin-ffmpeg 下载包大小",
                en: "Could not read Jellyfin-ffmpeg archive file size",
                de: "Die Dateigröße des Jellyfin-ffmpeg-Archivs konnte nicht gelesen werden",
                es: "No se pudo leer el tamaño del paquete de Jellyfin-ffmpeg"
            )
        case .ffmpegArchiveEmpty:
            return LocalizedEntry(
                zhHans: "Jellyfin-ffmpeg 压缩包为空",
                en: "Jellyfin-ffmpeg archive is empty",
                de: "Das Jellyfin-ffmpeg-Archiv ist leer",
                es: "El archivo comprimido de Jellyfin-ffmpeg está vacío"
            )
        case .ffmpegArchiveUnsafePath:
            return LocalizedEntry(
                zhHans: "Jellyfin-ffmpeg 压缩包包含不安全路径",
                en: "Jellyfin-ffmpeg archive contains unsafe paths",
                de: "Das Jellyfin-ffmpeg-Archiv enthält unsichere Pfade",
                es: "El archivo comprimido de Jellyfin-ffmpeg contiene rutas no seguras"
            )
        case .ffmpegMissingTar:
            return LocalizedEntry(
                zhHans: "系统缺少 /usr/bin/tar，无法安装 Jellyfin-ffmpeg",
                en: "/usr/bin/tar is missing; cannot install Jellyfin-ffmpeg",
                de: "/usr/bin/tar fehlt auf dem System; Jellyfin-ffmpeg kann nicht installiert werden",
                es: "Falta /usr/bin/tar en el sistema; no se puede instalar Jellyfin-ffmpeg"
            )
        case .ffmpegCannotInspectInstalledFile:
            return LocalizedEntry(
                zhHans: "无法检查 Jellyfin-ffmpeg 安装文件",
                en: "Could not inspect extracted Jellyfin-ffmpeg files",
                de: "Die entpackten Jellyfin-ffmpeg-Dateien konnten nicht geprüft werden",
                es: "No se pudieron comprobar los archivos extraídos de Jellyfin-ffmpeg"
            )
        case .ffmpegArchiveContainsSymlink:
            return LocalizedEntry(
                zhHans: "Jellyfin-ffmpeg 压缩包包含不允许的符号链接",
                en: "Jellyfin-ffmpeg archive contains disallowed symbolic links",
                de: "Das Jellyfin-ffmpeg-Archiv enthält unzulässige symbolische Links",
                es: "El archivo comprimido de Jellyfin-ffmpeg contiene enlaces simbólicos no permitidos"
            )
        case .ffmpegCannotReadInstallDir:
            return LocalizedEntry(
                zhHans: "无法读取 Jellyfin-ffmpeg 安装目录",
                en: "Could not read Jellyfin-ffmpeg installation directory",
                de: "Das Installationsverzeichnis von Jellyfin-ffmpeg konnte nicht gelesen werden",
                es: "No se pudo leer el directorio de instalación de Jellyfin-ffmpeg"
            )
        case .ffmpegInstalledMissingVideoToolbox:
            return LocalizedEntry(
                zhHans: "安装后的 Jellyfin-ffmpeg 不包含可用的 h264_videotoolbox 能力",
                en: "Installed Jellyfin-ffmpeg does not provide a working h264_videotoolbox encoder",
                de: "Das installierte Jellyfin-ffmpeg bietet keine funktionierende h264_videotoolbox-Unterstützung",
                es: "El Jellyfin-ffmpeg instalado no incluye capacidad funcional de h264_videotoolbox"
            )

        case .ffmpegReleaseInvalidFormat:
            return LocalizedEntry(
                zhHans: "Jellyfin 官方版本信息格式无法识别",
                en: "Unrecognized official Jellyfin release metadata format",
                de: "Das Format der offiziellen Jellyfin-Versionsinformationen wurde nicht erkannt",
                es: "No se reconoce el formato de la información de versión oficial de Jellyfin"
            )
        case .ffmpegReleaseUnavailable:
            return LocalizedEntry(
                zhHans: "Jellyfin 官方最新版本不可用",
                en: "Latest official Jellyfin release is unavailable",
                de: "Die neueste offizielle Jellyfin-Version ist nicht verfügbar",
                es: "La última versión oficial de Jellyfin no está disponible"
            )
        case .ffmpegReleaseMissingArm64Asset:
            return LocalizedEntry(
                zhHans: "官方版本中没有唯一的 macOS arm64 Jellyfin-ffmpeg 资产",
                en: "Official release does not contain a unique macOS arm64 Jellyfin-ffmpeg asset",
                de: "Die offizielle Version enthält kein eindeutiges macOS-arm64-Paket für Jellyfin-ffmpeg",
                es: "La versión oficial no contiene un paquete único de Jellyfin-ffmpeg para macOS arm64"
            )
        case .ffmpegReleaseUnsafeAssetSize:
            return LocalizedEntry(
                zhHans: "官方 Jellyfin-ffmpeg 下载包大小不在安全范围内",
                en: "Official Jellyfin-ffmpeg asset size is outside the safe range",
                de: "Die Paketgröße des offiziellen Jellyfin-ffmpeg liegt außerhalb des sicheren Bereichs",
                es: "El tamaño del paquete oficial de Jellyfin-ffmpeg está fuera del rango seguro"
            )
        case .ffmpegReleaseMissingDigest:
            return LocalizedEntry(
                zhHans: "官方 Jellyfin-ffmpeg 缺少可验证的 SHA-256 摘要，已拒绝安装",
                en: "Official Jellyfin-ffmpeg release lacks a verifiable SHA-256 digest; installation refused",
                de: "Dem offiziellen Jellyfin-ffmpeg fehlt eine überprüfbare SHA-256-Prüfsumme; Installation abgelehnt",
                es: "Al paquete oficial de Jellyfin-ffmpeg le falta un resumen SHA-256 verificable; instalación rechazada"
            )
        case .ffmpegReleaseInvalidDownloadURL:
            return LocalizedEntry(
                zhHans: "官方 Jellyfin-ffmpeg 下载地址无效",
                en: "Official Jellyfin-ffmpeg download URL is invalid",
                de: "Die offizielle Download-Adresse für Jellyfin-ffmpeg ist ungültig",
                es: "La dirección de descarga oficial de Jellyfin-ffmpeg no es válida"
            )
        case .ffmpegReleaseUntrustedRedirect:
            return LocalizedEntry(
                zhHans: "下载地址跳转到了不受信任的主机",
                en: "Download URL redirected to an untrusted host",
                de: "Die Download-Adresse hat auf einen nicht vertrauenswürdigen Host weitergeleitet",
                es: "La dirección de descarga redirigió a un servidor no confiable"
            )

        // Proxies
        case .chunkedTrailerTooLong:
            return LocalizedEntry(
                zhHans: "chunked body 的 trailer 过长",
                en: "Chunked body trailer is too long",
                de: "Trailer des Chunked-Body ist zu lang",
                es: "El tráiler del cuerpo fragmentado es demasiado largo"
            )
        case .chunkedMissingTerminator:
            return LocalizedEntry(
                zhHans: "chunked body 缺少结束换行",
                en: "Chunked body is missing terminating CRLF",
                de: "Dem Chunked-Body fehlt der abschließende Zeilenumbruch",
                es: "Falta el salto de línea final en el cuerpo fragmentado"
            )
        case .chunkedSizeLineTooLong:
            return LocalizedEntry(
                zhHans: "chunked body 的块大小行过长",
                en: "Chunked body size line is too long",
                de: "Die Größenzeile des Chunked-Body ist zu lang",
                es: "La línea de tamaño del cuerpo fragmentado es demasiado larga"
            )
        case .chunkedInvalidSize:
            return LocalizedEntry(
                zhHans: "chunked body 的块大小无效",
                en: "Invalid chunk size in chunked body",
                de: "Ungültige Blockgröße im Chunked-Body",
                es: "Tamaño de bloque no válido en el cuerpo fragmentado"
            )
        case .chunkedParserNotInitialized:
            return LocalizedEntry(
                zhHans: "chunked body 解析器未初始化",
                en: "Chunked body parser is not initialized",
                de: "Chunked-Body-Parser ist nicht initialisiert",
                es: "El analizador de cuerpo fragmentado no está inicializado"
            )

        case .uploadProxyStopped:
            return LocalizedEntry(
                zhHans: "上传代理已停止",
                en: "Upload proxy stopped",
                de: "Upload-Proxy gestoppt",
                es: "Proxy de subida detenido"
            )
        case .proxyDuplicateStart:
            return LocalizedEntry(
                zhHans: "重复启动",
                en: "Already started",
                de: "Bereits gestartet",
                es: "Inicio duplicado"
            )
        case .proxyNoPortAssigned:
            return LocalizedEntry(
                zhHans: "系统未分配监听端口",
                en: "System did not assign a listening port",
                de: "Das System hat keinen Port zugewiesen",
                es: "El sistema no asignó un puerto de escucha"
            )
        case .uploadInvalidArtifactURL:
            return LocalizedEntry(
                zhHans: "NAS 产物地址无效",
                en: "Invalid NAS artifact URL",
                de: "Ungültige NAS-Artefaktadresse",
                es: "Dirección de artefacto del NAS no válida"
            )
        case .uploadCannotConnectNAS:
            return LocalizedEntry(
                zhHans: "无法连接 NAS",
                en: "Cannot connect to NAS",
                de: "Keine Verbindung zum NAS",
                es: "No se puede conectar con el NAS"
            )
        case .uploadInvalidHTTPResponse:
            return LocalizedEntry(
                zhHans: "NAS 返回了无效 HTTP 响应",
                en: "NAS returned an invalid HTTP response",
                de: "NAS hat eine ungültige HTTP-Antwort geliefert",
                es: "El NAS devolvió una respuesta HTTP no válida"
            )
        case .uploadCancelled:
            return LocalizedEntry(
                zhHans: "上传任务已取消",
                en: "Upload cancelled",
                de: "Upload abgebrochen",
                es: "Subida cancelada"
            )
        case .uploadClientClosedEarly:
            return LocalizedEntry(
                zhHans: "客户端在产物接收完成前关闭连接",
                en: "Client closed connection before artifact body completed",
                de: "Client hat die Verbindung vor Abschluss der Übertragung geschlossen",
                es: "El cliente cerró la conexión antes de completar el envío del artefacto"
            )

        case .sourceProxyStopped:
            return LocalizedEntry(
                zhHans: "取源代理已停止",
                en: "Source proxy stopped",
                de: "Quell-Proxy gestoppt",
                es: "Proxy de origen detenido"
            )

        default:
            // Exhaustive fallback for keys handled in uiEntry(for:)
            return uiEntry(for: key) ?? LocalizedEntry(zhHans: key.rawValue, en: key.rawValue, de: key.rawValue, es: key.rawValue)
        }
    }
    // swiftlint:enable cyclomatic_complexity function_body_length

    // MARK: - Parameterized System & Error Formatting

    static func headlessStartFailed(_ error: Error, locale: AppLocale = I18n.locale) -> String {
        format(LocalizedEntry(
            zhHans: "[MovieClaw] 启动失败：\(error)\n",
            en: "[MovieClaw] Failed to start: \(error)\n",
            de: "[MovieClaw] Start fehlgeschlagen: \(error)\n",
            es: "[MovieClaw] Error al iniciar: \(error)\n"
        ), locale: locale)
    }

    static func ffmpegUnavailableAtPath(_ path: String, locale: AppLocale = I18n.locale) -> String {
        format(LocalizedEntry(
            zhHans: "未检测到可用的 Jellyfin-ffmpeg：\(path)",
            en: "No usable Jellyfin-ffmpeg found at: \(path)",
            de: "Kein verwendbares Jellyfin-ffmpeg gefunden unter: \(path)",
            es: "No se detectó un Jellyfin-ffmpeg válido en: \(path)"
        ), locale: locale)
    }

    static func cliUnknownArgument(_ argument: String, locale: AppLocale = I18n.locale) -> String {
        format(LocalizedEntry(
            zhHans: "不认识的参数：\(argument)",
            en: "Unrecognized argument: \(argument)",
            de: "Unbekanntes Argument: \(argument)",
            es: "Argumento desconocido: \(argument)"
        ), locale: locale)
    }

    static func cliMissingArgumentValue(_ key: String, locale: AppLocale = I18n.locale) -> String {
        format(LocalizedEntry(
            zhHans: "参数 --\(key) 缺少值",
            en: "Missing value for --\(key)",
            de: "Für --\(key) fehlt ein Wert",
            es: "Falta el valor del parámetro --\(key)"
        ), locale: locale)
    }

    static func keychainOperationFailed(
        detail: String?,
        status: Int32,
        hint: String?,
        locale: AppLocale = I18n.locale
    ) -> String {
        let head: String
        if let detail {
            head = format(LocalizedEntry(
                zhHans: "钥匙串操作失败：\(detail)（状态码 \(status)）",
                en: "Keychain operation failed: \(detail) (status \(status))",
                de: "Schlüsselbund-Vorgang fehlgeschlagen: \(detail) (Statuscode \(status))",
                es: "Falló la operación del llavero: \(detail) (código \(status))"
            ), locale: locale)
        } else {
            head = format(LocalizedEntry(
                zhHans: "钥匙串操作失败（状态码 \(status)）",
                en: "Keychain operation failed (status \(status))",
                de: "Schlüsselbund-Vorgang fehlgeschlagen (Statuscode \(status))",
                es: "Falló la operación del llavero (código \(status))"
            ), locale: locale)
        }
        guard let hint else { return head }
        let sep = locale == .zhHans ? "。" : ". " // i18n-ignore
        return head + sep + hint
    }

    static func pairingBadResponse(_ detail: String, locale: AppLocale = I18n.locale) -> String {
        format(LocalizedEntry(
            zhHans: "服务器返回了预期之外的内容：\(detail)",
            en: "Server returned an unexpected response: \(detail)",
            de: "Der Server hat eine unerwartete Antwort zurückgegeben: \(detail)",
            es: "El servidor devolvió una respuesta inesperada: \(detail)"
        ), locale: locale)
    }

    static func pairingServerHTTP(_ status: Int, locale: AppLocale = I18n.locale) -> String {
        format(LocalizedEntry(
            zhHans: "服务器返回 HTTP \(status)",
            en: "Server returned HTTP \(status)",
            de: "Server antwortete mit HTTP \(status)",
            es: "El servidor devolvió HTTP \(status)"
        ), locale: locale)
    }

    static func probeExecutableNotFound(_ path: String, locale: AppLocale = I18n.locale) -> String {
        format(LocalizedEntry(
            zhHans: "找不到可执行的 ffmpeg：\(path)",
            en: "Executable ffmpeg not found at: \(path)",
            de: "Ausführbares ffmpeg nicht gefunden unter: \(path)",
            es: "No se encontró un ejecutable de ffmpeg en: \(path)"
        ), locale: locale)
    }

    static func probeExecutionFailed(_ tail: Substring, locale: AppLocale = I18n.locale) -> String {
        format(LocalizedEntry(
            zhHans: "ffmpeg 能力探测失败：\(tail)",
            en: "ffmpeg capability probe failed: \(tail)",
            de: "Prüfung der ffmpeg-Fähigkeiten fehlgeschlagen: \(tail)",
            es: "Falló la comprobación de capacidades de ffmpeg: \(tail)"
        ), locale: locale)
    }

    static func jobCannotLaunchFFmpeg(_ reason: String, locale: AppLocale = I18n.locale) -> String {
        format(LocalizedEntry(
            zhHans: "无法启动 ffmpeg：\(reason)",
            en: "Could not launch ffmpeg: \(reason)",
            de: "ffmpeg konnte nicht gestartet werden: \(reason)",
            es: "No se pudo iniciar ffmpeg: \(reason)"
        ), locale: locale)
    }

    static func jobFFmpegExitCode(_ code: Int32, locale: AppLocale = I18n.locale) -> String {
        format(LocalizedEntry(
            zhHans: "ffmpeg 退出码：\(code)",
            en: "ffmpeg exit code: \(code)",
            de: "ffmpeg-Exit-Code: \(code)",
            es: "Código de salida de ffmpeg: \(code)"
        ), locale: locale)
    }

    static func watchdogNoProgress(seconds: Int, locale: AppLocale = I18n.locale) -> String {
        format(LocalizedEntry(
            zhHans: "ffmpeg 已经 \(seconds) 秒没有任何进度（卡住了），Worker 已强制结束它",
            en: "ffmpeg reported no progress for \(seconds)s (stalled); terminated by Worker",
            de: "ffmpeg meldete seit \(seconds) Sek. keinen Fortschritt (blockiert); vom Worker beendet",
            es: "ffmpeg lleva \(seconds) s sin progreso (bloqueado); el Worker lo ha finalizado"
        ), locale: locale)
    }

    static func watchdogNoInitialProgress(seconds: Int, locale: AppLocale = I18n.locale) -> String {
        format(LocalizedEntry(
            zhHans: "ffmpeg 起转 \(seconds) 秒仍没有任何进度（卡住了），Worker 已强制结束它",
            en: "ffmpeg reported no initial progress \(seconds)s after starting (stalled); terminated by Worker",
            de: "ffmpeg meldete \(seconds) Sek. nach dem Start noch keinen Fortschritt (blockiert); vom Worker beendet",
            es: "ffmpeg no mostró progreso \(seconds) s después de arrancar (bloqueado); el Worker lo ha finalizado"
        ), locale: locale)
    }

    static func coreCannotLaunchReason(_ reason: String, locale: AppLocale = I18n.locale) -> String {
        format(LocalizedEntry(
            zhHans: "无法启动（\(reason)）",
            en: "failed to launch (\(reason))",
            de: "Start fehlgeschlagen (\(reason))",
            es: "no se pudo iniciar (\(reason))"
        ), locale: locale)
    }

    static func coreHangReason(seconds: Int, locale: AppLocale = I18n.locale) -> String {
        format(LocalizedEntry(
            zhHans: "\(seconds) 秒无响应",
            en: "unresponsive for \(seconds)s",
            de: "\(seconds) Sek. keine Rückmeldung",
            es: "sin respuesta durante \(seconds) s"
        ), locale: locale)
    }

    static func coreSignalReason(signal: Int32, locale: AppLocale = I18n.locale) -> String {
        format(LocalizedEntry(
            zhHans: "被信号 \(signal) 终止",
            en: "terminated by signal \(signal)",
            de: "durch Signal \(signal) beendet",
            es: "terminado por la señal \(signal)"
        ), locale: locale)
    }

    static func coreExitCodeReason(code: Int32, locale: AppLocale = I18n.locale) -> String {
        format(LocalizedEntry(
            zhHans: "退出码 \(code)",
            en: "exit code \(code)",
            de: "Exit-Code \(code)",
            es: "código de salida \(code)"
        ), locale: locale)
    }

    static func coreRecoveringStatus(
        reason: String,
        delay: Int,
        attempt: Int,
        locale: AppLocale = I18n.locale
    ) -> String {
        format(LocalizedEntry(
            zhHans: "转码内核刚才\(reason)，\(delay) 秒后自动重启（第 \(attempt) 次）",
            en: "Transcoding core \(reason); restarting automatically in \(delay)s (attempt \(attempt))",
            de: "Transkodierungskern vor Kurzem \(reason); automatischer Neustart in \(delay) Sek. (Versuch \(attempt))",
            es: "El núcleo de transcodificación sufrió \(reason); reiniciando automáticamente en \(delay) s (intento \(attempt))"
        ), locale: locale)
    }

    static func coreCrashLoopStatus(
        minutes: Int,
        limit: Int,
        reason: String,
        locale: AppLocale = I18n.locale
    ) -> String {
        format(LocalizedEntry(
            zhHans: "转码内核 \(minutes) 分钟内崩溃了 \(limit) 次（最近一次：\(reason)），已停止自动重启",
            en: "Transcoding core crashed \(limit) times within \(minutes) min (last: \(reason)); automatic restart stopped",
            de: "Transkodierungskern ist innerhalb von \(minutes) Min. \(limit)-mal abgestürzt (zuletzt: \(reason)); automatischer Neustart gestoppt",
            es: "El núcleo de transcodificación falló \(limit) veces en \(minutes) min (última vez: \(reason)); se detuvo el reinicio automático"
        ), locale: locale)
    }

    static func coreHighMemoryReason(megabytes: UInt64, locale: AppLocale = I18n.locale) -> String {
        format(LocalizedEntry(
            zhHans: "内存占用过高（\(megabytes) MB）",
            en: "high memory usage (\(megabytes) MB)",
            de: "hoher Speicherverbrauch (\(megabytes) MB)",
            es: "uso elevado de memoria (\(megabytes) MB)"
        ), locale: locale)
    }

    static func workerReconnectingIn(seconds: Int, locale: AppLocale = I18n.locale) -> String {
        format(LocalizedEntry(
            zhHans: "\(seconds) 秒后重连",
            en: "Reconnecting in \(seconds)s",
            de: "Neuverbindung in \(seconds) Sek.",
            es: "Reconectando en \(seconds) s"
        ), locale: locale)
    }

    static func workerHandshakeTimeout(seconds: Int, locale: AppLocale = I18n.locale) -> String {
        format(LocalizedEntry(
            zhHans: "连接 NAS 超时：\(seconds) 秒内没有完成握手，稍后自动重连",
            en: "NAS connection timed out: handshake did not complete within \(seconds)s; reconnecting automatically",
            de: "Zeitüberschreitung beim Verbinden mit dem NAS: Handshake nicht innerhalb von \(seconds) Sek. abgeschlossen; automatische Neuverbindung folgt",
            es: "Tiempo de conexión con el NAS agotado: no se completó el saludo en \(seconds) s; se reconectará automáticamente"
        ), locale: locale)
    }

    static func workerControlDisconnectedPOSIX(code: Int, locale: AppLocale = I18n.locale) -> String {
        format(LocalizedEntry(
            zhHans: "NAS 控制连接已断开（系统错误 \(code)），稍后自动重连",
            en: "NAS control connection closed (system error \(code)); reconnecting automatically",
            de: "NAS-Steuerverbindung getrennt (Systemfehler \(code)); automatische Neuverbindung folgt",
            es: "Conexión de control con el NAS desconectada (error del sistema \(code)); se reconectará automáticamente"
        ), locale: locale)
    }

    static func workerHandshake5xx(_ status: Int, locale: AppLocale = I18n.locale) -> String {
        format(LocalizedEntry(
            zhHans: "NAS 暂时不可用（HTTP \(status)），稍后自动重连",
            en: "NAS is temporarily unavailable (HTTP \(status)); reconnecting automatically",
            de: "NAS ist vorübergehend nicht erreichbar (HTTP \(status)); automatische Neuverbindung folgt",
            es: "El NAS no está disponible temporalmente (HTTP \(status)); se reconectará automáticamente"
        ), locale: locale)
    }

    static func workerHandshakeRejected(_ status: Int, locale: AppLocale = I18n.locale) -> String {
        format(LocalizedEntry(
            zhHans: "NAS 拒绝了连接（HTTP \(status)）",
            en: "NAS rejected the connection (HTTP \(status))",
            de: "NAS hat die Verbindung abgelehnt (HTTP \(status))",
            es: "El NAS rechazó la conexión (HTTP \(status))"
        ), locale: locale)
    }

    static func workerUploadProxyStartFailed(_ reason: String, locale: AppLocale = I18n.locale) -> String {
        format(LocalizedEntry(
            zhHans: "无法启动远程产物上传代理：\(reason)",
            en: "Could not start artifact upload proxy: \(reason)",
            de: "Artefakt-Upload-Proxy konnte nicht gestartet werden: \(reason)",
            es: "No se pudo iniciar el proxy de subida de artefactos: \(reason)"
        ), locale: locale)
    }

    static func workerBreakerStatus(failures: Int, locale: AppLocale = I18n.locale) -> String {
        format(LocalizedEntry(
            zhHans: "连续 \(failures) 个任务刚开始就失败，暂停接单并自检",
            en: "\(failures) consecutive jobs failed right after starting; pausing new jobs for self-check",
            de: "\(failures) Aufgaben in Folge sofort fehlgeschlagen; neue Aufgaben pausiert zur Selbstprüfung",
            es: "\(failures) tareas seguidas fallaron al empezar; pausando nuevas tareas para autocomprobación"
        ), locale: locale)
    }

    static func workerBreakerFFmpegUnusable(path: String, locale: AppLocale = I18n.locale) -> String {
        format(LocalizedEntry(
            zhHans: "自检发现 ffmpeg 不可用（\(path)），已停止接单。请在设置的「转码」页重新下载或换一个 ffmpeg。",
            en: "Self-check found ffmpeg unusable (\(path)); stopped accepting jobs. Re-download or choose another ffmpeg in the Transcode tab of settings.",
            de: "Die Selbstprüfung hat festgestellt, dass ffmpeg nicht verwendbar ist (\(path)); Annahme gestoppt. Lade es in den Einstellungen unter „Transkodierung“ erneut herunter oder wähle ein anderes ffmpeg.",
            es: "La autocomprobación detectó que ffmpeg no es utilizable (\(path)) y se detuvo la recepción de tareas. Vuelve a descargarlo o elige otro ffmpeg en la pestaña «Transcodificación» de ajustes."
        ), locale: locale)
    }

    static func ffmpegExtractFailed(_ tail: Substring, locale: AppLocale = I18n.locale) -> String {
        format(LocalizedEntry(
            zhHans: "解压 Jellyfin-ffmpeg 失败：\(tail)",
            en: "Failed to extract Jellyfin-ffmpeg: \(tail)",
            de: "Entpacken von Jellyfin-ffmpeg fehlgeschlagen: \(tail)",
            es: "Error al extraer Jellyfin-ffmpeg: \(tail)"
        ), locale: locale)
    }

    static func ffmpegReleaseHTTPFailed(_ status: Int, locale: AppLocale = I18n.locale) -> String {
        format(LocalizedEntry(
            zhHans: "无法读取 Jellyfin 官方版本信息（HTTP \(status)）",
            en: "Could not fetch official Jellyfin release info (HTTP \(status))",
            de: "Offizielle Jellyfin-Versionsinformationen konnten nicht geladen werden (HTTP \(status))",
            es: "No se pudo leer la información de versión oficial de Jellyfin (HTTP \(status))"
        ), locale: locale)
    }

    static func ffmpegSaveDownloadFailed(_ reason: String, locale: AppLocale = I18n.locale) -> String {
        format(LocalizedEntry(
            zhHans: "保存 Jellyfin-ffmpeg 下载包失败：\(reason)",
            en: "Failed to save downloaded Jellyfin-ffmpeg archive: \(reason)",
            de: "Gespeichertes Jellyfin-ffmpeg-Archiv konnte nicht gesichert werden: \(reason)",
            es: "Error al guardar el paquete descargado de Jellyfin-ffmpeg: \(reason)"
        ), locale: locale)
    }

    static func uploadProxyStartFailed(_ message: String, locale: AppLocale = I18n.locale) -> String {
        format(LocalizedEntry(
            zhHans: "上传代理启动失败：\(message)",
            en: "Upload proxy failed to start: \(message)",
            de: "Upload-Proxy konnte nicht gestartet werden: \(message)",
            es: "Error al iniciar el proxy de subida: \(message)"
        ), locale: locale)
    }

    static func uploadDrainTimeout(jobID: String, locale: AppLocale = I18n.locale) -> String {
        format(LocalizedEntry(
            zhHans: "产物上传等待超时：job=\(jobID)",
            en: "Timed out waiting for artifact uploads: job=\(jobID)",
            de: "Zeitüberschreitung beim Warten auf Artefakt-Uploads: job=\(jobID)",
            es: "Tiempo agotado esperando la subida de artefactos: job=\(jobID)"
        ), locale: locale)
    }

    static func uploadRejectedNotWhitelisted(filename: String, locale: AppLocale = I18n.locale) -> String {
        format(LocalizedEntry(
            zhHans: "产物文件名不在 Worker 白名单内，已拒收：name=\(filename)（NAS 可能比本 Worker 新，请把 MovieClaw 转码器更新到与服务端相同的版本）",
            en: "Artifact filename is not in the Worker allowlist and was rejected: name=\(filename) (the NAS may be newer than this Worker; update MovieClaw Transcoder to match the server)",
            de: "Artefaktdateiname steht nicht auf der Worker-Positivliste und wurde abgelehnt: name=\(filename) (das NAS ist möglicherweise neuer als dieser Worker; aktualisiere MovieClaw Transcoder auf die Server-Version)",
            es: "El nombre del artefacto no está en la lista permitida del Worker y se rechazó: name=\(filename) (puede que el NAS sea más reciente; actualiza MovieClaw Transcoder a la misma versión del servidor)"
        ), locale: locale)
    }

    static func uploadInvalidURLFailure(filename: String, reason: String, locale: AppLocale = I18n.locale) -> String {
        format(LocalizedEntry(
            zhHans: "产物上传失败：name=\(filename) reason=\(reason)",
            en: "Artifact upload failed: name=\(filename) reason=\(reason)",
            de: "Artefakt-Upload fehlgeschlagen: name=\(filename) reason=\(reason)",
            es: "Falló la subida del artefacto: name=\(filename) reason=\(reason)"
        ), locale: locale)
    }

    static func uploadNASReturnedHTTP(_ status: Int, locale: AppLocale = I18n.locale) -> String {
        format(LocalizedEntry(
            zhHans: "NAS 返回 HTTP \(status)",
            en: "NAS returned HTTP \(status)",
            de: "NAS antwortete mit HTTP \(status)",
            es: "El NAS devolvió HTTP \(status)"
        ), locale: locale)
    }

    static func uploadExhaustedFailure(
        filename: String,
        bytes: Int,
        attempts: Int,
        status: Int,
        reason: String,
        locale: AppLocale = I18n.locale
    ) -> String {
        format(LocalizedEntry(
            zhHans: "产物上传失败：name=\(filename) bytes=\(bytes) attempts=\(attempts) status=\(status) reason=\(reason)",
            en: "Artifact upload failed: name=\(filename) bytes=\(bytes) attempts=\(attempts) status=\(status) reason=\(reason)",
            de: "Artefakt-Upload fehlgeschlagen: name=\(filename) bytes=\(bytes) attempts=\(attempts) status=\(status) reason=\(reason)",
            es: "Falló la subida del artefacto: name=\(filename) bytes=\(bytes) attempts=\(attempts) status=\(status) reason=\(reason)"
        ), locale: locale)
    }

    static func uploadLoopbackFailed(_ error: String, locale: AppLocale = I18n.locale) -> String {
        format(LocalizedEntry(
            zhHans: "回环连接失败：\(error)",
            en: "Loopback connection failed: \(error)",
            de: "Loopback-Verbindung fehlgeschlagen: \(error)",
            es: "Falló la conexión local: \(error)"
        ), locale: locale)
    }

    static func uploadReceiveFailed(_ error: String, locale: AppLocale = I18n.locale) -> String {
        format(LocalizedEntry(
            zhHans: "接收产物时连接失败：\(error)",
            en: "Connection failed while receiving artifact: \(error)",
            de: "Verbindungsfehler beim Empfang des Artefakts: \(error)",
            es: "Falló la conexión al recibir el artefacto: \(error)"
        ), locale: locale)
    }

    static func uploadProxyRejected(filename: String, status: Int, reason: String, locale: AppLocale = I18n.locale) -> String {
        format(LocalizedEntry(
            zhHans: "产物上传代理拒绝：name=\(filename) HTTP \(status) \(reason)",
            en: "Artifact upload proxy rejected request: name=\(filename) HTTP \(status) \(reason)",
            de: "Artefakt-Upload-Proxy hat Anfrage abgelehnt: name=\(filename) HTTP \(status) \(reason)",
            es: "El proxy de subida rechazó el artefacto: name=\(filename) HTTP \(status) \(reason)"
        ), locale: locale)
    }

    static func sourceProxyListenFailed(_ message: String, locale: AppLocale = I18n.locale) -> String {
        format(LocalizedEntry(
            zhHans: "取源代理无法监听本机端口：\(message)",
            en: "Source proxy could not listen on local port: \(message)",
            de: "Quell-Proxy konnte keinen lokalen Port öffnen: \(message)",
            es: "El proxy de origen no pudo escuchar en un puerto local: \(message)"
        ), locale: locale)
    }

    static func fmp4InvalidBoxSize(kind: String, size: UInt64, locale: AppLocale = I18n.locale) -> String {
        format(LocalizedEntry(
            zhHans: "分片化 MP4 里出现了长度不合理的盒子（\(kind) \(size) 字节）",
            en: "Fragmented MP4 contains a box with an invalid size (\(kind), \(size) bytes)",
            de: "Fragmentiertes MP4 enthält eine Box mit ungültiger Länge (\(kind), \(size) Byte)",
            es: "El MP4 fragmentado contiene una caja con longitud no válida (\(kind), \(size) bytes)"
        ), locale: locale)
    }
}
