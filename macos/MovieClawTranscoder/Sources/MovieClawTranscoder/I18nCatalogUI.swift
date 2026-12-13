import Foundation

extension I18n {
    // swiftlint:disable cyclomatic_complexity function_body_length
    static func uiEntry(for key: L10nKey) -> LocalizedEntry? {
        switch key {
        case .appName:
            return LocalizedEntry(
                zhHans: "MovieClaw 转码器",
                en: "MovieClaw Transcoder",
                de: "MovieClaw Transcoder",
                es: "MovieClaw Transcoder"
            )
        case .commonCancel:
            return LocalizedEntry(zhHans: "取消", en: "Cancel", de: "Abbrechen", es: "Cancelar")
        case .commonRetry:
            return LocalizedEntry(zhHans: "重试", en: "Retry", de: "Erneut versuchen", es: "Reintentar")
        case .commonDownload:
            return LocalizedEntry(zhHans: "下载", en: "Download", de: "Herunterladen", es: "Descargar")
        case .commonContinue:
            return LocalizedEntry(zhHans: "继续", en: "Continue", de: "Fortfahren", es: "Continuar")
        case .commonBack:
            return LocalizedEntry(zhHans: "返回", en: "Back", de: "Zurück", es: "Volver")
        case .commonDone:
            return LocalizedEntry(zhHans: "完成", en: "Done", de: "Fertig", es: "Listo")
        case .commonCopied:
            return LocalizedEntry(zhHans: "已复制", en: "Copied", de: "Kopiert", es: "Copiado")
        case .commonOK:
            return LocalizedEntry(zhHans: "好", en: "OK", de: "OK", es: "Aceptar")

        // Menu bar & status presentation
        case .menuBarAccessibilityBusy:
            return LocalizedEntry(
                zhHans: "MovieClaw 转码器：转码中",
                en: "MovieClaw Transcoder: Transcoding",
                de: "MovieClaw Transcoder: Transkodiert",
                es: "MovieClaw Transcoder: Transcodificando"
            )
        case .menuBarAccessibilityAttention:
            return LocalizedEntry(
                zhHans: "MovieClaw 转码器：需要注意",
                en: "MovieClaw Transcoder: Needs attention",
                de: "MovieClaw Transcoder: Aufmerksamkeit erforderlich",
                es: "MovieClaw Transcoder: Requiere atención"
            )
        case .menuConnect:
            return LocalizedEntry(zhHans: "连接", en: "Connect", de: "Verbinden", es: "Conectar")
        case .menuDisconnect:
            return LocalizedEntry(zhHans: "断开连接", en: "Disconnect", de: "Verbindung trennen", es: "Desconectar")
        case .menuReconnectNow:
            return LocalizedEntry(zhHans: "立即重连", en: "Reconnect now", de: "Jetzt neu verbinden", es: "Reconectar ahora")
        case .menuOpenLog:
            return LocalizedEntry(zhHans: "打开日志", en: "Open log", de: "Protokoll öffnen", es: "Abrir registro")
        case .menuCopyDiagnostics:
            return LocalizedEntry(
                zhHans: "复制诊断信息",
                en: "Copy diagnostics",
                de: "Diagnoseinfos kopieren",
                es: "Copiar información de diagnóstico"
            )

        case .stateUnconnected:
            return LocalizedEntry(zhHans: "未连接", en: "Not connected", de: "Nicht verbunden", es: "Sin conexión")
        case .stateUnpaired:
            return LocalizedEntry(zhHans: "未配对", en: "Not paired", de: "Nicht gekoppelt", es: "Sin emparejar")
        case .stateStarting:
            return LocalizedEntry(zhHans: "启动中", en: "Starting", de: "Startet", es: "Iniciando")
        case .stateConnecting:
            return LocalizedEntry(zhHans: "连接中", en: "Connecting", de: "Verbindet", es: "Conectando")
        case .stateReconnecting:
            return LocalizedEntry(zhHans: "等待重连", en: "Reconnecting", de: "Verbindet neu", es: "Reconectando")
        case .stateIdle:
            return LocalizedEntry(zhHans: "空闲", en: "Idle", de: "Bereit", es: "Inactivo")
        case .stateTranscoding:
            return LocalizedEntry(zhHans: "转码中", en: "Transcoding", de: "Transkodiert", es: "Transcodificando")
        case .stateDraining:
            return LocalizedEntry(zhHans: "暂停接单", en: "Draining", de: "Pausiert", es: "En pausa")
        case .stateStopped:
            return LocalizedEntry(zhHans: "已停止", en: "Stopped", de: "Gestoppt", es: "Detenido")
        case .stateError:
            return LocalizedEntry(zhHans: "出错", en: "Error", de: "Fehler", es: "Error")

        // PanelModel & PanelView
        case .healthStarting:
            return LocalizedEntry(
                zhHans: "正在准备画面",
                en: "Preparing video",
                de: "Video wird vorbereitet",
                es: "Preparando vídeo"
            )
        case .healthViewerPaused:
            return LocalizedEntry(
                zhHans: "观众暂停了",
                en: "Viewer paused",
                de: "Wiedergabe pausiert",
                es: "Reproducción en pausa"
            )
        case .healthAhead:
            return LocalizedEntry(
                zhHans: "已提前准备好",
                en: "Buffered ahead",
                de: "Im Voraus gepuffert",
                es: "Preparado por adelantado"
            )
        case .healthSmooth:
            return LocalizedEntry(
                zhHans: "播放流畅",
                en: "Playing smoothly",
                de: "Flüssige Wiedergabe",
                es: "Reproducción fluida"
            )
        case .healthTight:
            return LocalizedEntry(
                zhHans: "刚好跟得上",
                en: "Barely keeping up",
                de: "Gerade schnell genug",
                es: "Al límite de velocidad"
            )
        case .healthLagging:
            return LocalizedEntry(
                zhHans: "转码跟不上",
                en: "Falling behind",
                de: "Transkodierung zu langsam",
                es: "Transcodificación lenta"
            )

        case .actionConnect:
            return LocalizedEntry(zhHans: "连接", en: "Connect", de: "Verbinden", es: "Conectar")
        case .actionRetry:
            return LocalizedEntry(zhHans: "重试", en: "Retry", de: "Erneut versuchen", es: "Reintentar")
        case .actionReconnect:
            return LocalizedEntry(zhHans: "立即重连", en: "Reconnect now", de: "Jetzt neu verbinden", es: "Reconectar ahora")
        case .actionOpenSettings:
            return LocalizedEntry(
                zhHans: "打开设置",
                en: "Open settings",
                de: "Einstellungen öffnen",
                es: "Abrir ajustes"
            )
        case .actionPairAgain:
            return LocalizedEntry(
                zhHans: "重新配对",
                en: "Pair again",
                de: "Erneut koppeln",
                es: "Volver a emparejar"
            )
        case .actionCopyDiagnostics:
            return LocalizedEntry(
                zhHans: "复制诊断",
                en: "Copy diagnostics",
                de: "Diagnose kopieren",
                es: "Copiar diagnóstico"
            )
        case .actionOpenLog:
            return LocalizedEntry(
                zhHans: "查看日志",
                en: "View log",
                de: "Protokoll anzeigen",
                es: "Ver registro"
            )

        case .noticeNotConnectedTitle:
            return LocalizedEntry(
                zhHans: "没有连接",
                en: "Not connected",
                de: "Nicht verbunden",
                es: "Sin conexión"
            )
        case .noticeNotConnectedDetail:
            return LocalizedEntry(
                zhHans: "连接后开始接收转码任务。",
                en: "Connect to start receiving transcoding jobs.",
                de: "Verbinde dich, um Transkodierungsaufgaben zu empfangen.",
                es: "Conéctate para empezar a recibir tareas de transcodificación."
            )
        case .noticeUnpairedTitle:
            return LocalizedEntry(
                zhHans: "还没有配对",
                en: "Not paired yet",
                de: "Noch nicht gekoppelt",
                es: "Aún sin emparejar"
            )
        case .noticeUnpairedDetail:
            return LocalizedEntry(
                zhHans: "打开设置，找到你的 movieclaw 并在网页上批准这台 Mac。",
                en: "Open settings to find your movieclaw server and approve this Mac on the web.",
                de: "Öffne die Einstellungen, suche deinen movieclaw-Server und gib diesen Mac im Web frei.",
                es: "Abre los ajustes para buscar tu servidor movieclaw y aprobar este Mac en la web."
            )
        case .subtitlePaired:
            return LocalizedEntry(zhHans: "已配对", en: "Paired", de: "Gekoppelt", es: "Emparejado")
        case .subtitleUnpaired:
            return LocalizedEntry(
                zhHans: "还没有连接任何 movieclaw",
                en: "Not connected to any movieclaw server",
                de: "Noch mit keinem movieclaw-Server verbunden",
                es: "Aún no conectado a ningún servidor movieclaw"
            )
        case .noticeConnectingNAS:
            return LocalizedEntry(
                zhHans: "正在连接 NAS",
                en: "Connecting to NAS",
                de: "Verbindung zum NAS wird hergestellt",
                es: "Conectando con el NAS"
            )
        case .noticeReconnectingTitle:
            return LocalizedEntry(
                zhHans: "正在重连 NAS",
                en: "Reconnecting to NAS",
                de: "Erneut mit NAS verbinden",
                es: "Reconectando con el NAS"
            )
        case .noticeErrorTitle:
            return LocalizedEntry(
                zhHans: "出错了",
                en: "Something went wrong",
                de: "Ein Fehler ist aufgetreten",
                es: "Se produjo un error"
            )
        case .noticeDisconnectedTitle:
            return LocalizedEntry(zhHans: "已断开", en: "Disconnected", de: "Getrennt", es: "Desconectado")
        case .noticeDisconnectedDetail:
            return LocalizedEntry(
                zhHans: "连接后重新开始接收转码任务。",
                en: "Connect to resume receiving transcoding jobs.",
                de: "Verbinde dich, um wieder Transkodierungsaufgaben zu empfangen.",
                es: "Conéctate para volver a recibir tareas de transcodificación."
            )

        case .problemAuthRejectedTitle:
            return LocalizedEntry(
                zhHans: "这台 Mac 的授权已失效",
                en: "Authorization for this Mac has expired",
                de: "Die Autorisierung für diesen Mac ist abgelaufen",
                es: "La autorización de este Mac ha caducado"
            )
        case .problemAuthRejectedDetail:
            return LocalizedEntry(
                zhHans: "凭证无效或已被吊销，请在网页「设置 → 设备」重新配对。\n重新配对后会立刻连上；在那之前每 5 分钟自动再试一次。",
                en: "This Mac's credential is invalid or has been revoked. Pair again under \"Settings → Devices\" on the web.\nPairing again reconnects immediately; until then, it retries automatically every 5 minutes.",
                de: "Die Zugangsdaten dieses Mac sind ungültig oder wurden widerrufen. Bitte kopple ihn im Web unter „Einstellungen → Geräte“ erneut.\nNach erneutem Koppeln wird sofort verbunden; bis dahin wird es alle 5 Minuten automatisch erneut versucht.",
                es: "La credencial de este Mac no es válida o fue revocada. Vuelve a emparejarlo en «Ajustes → Dispositivos» en la web.\nAl volver a emparejar se conectará de inmediato; mientras tanto, se reintentará automáticamente cada 5 minutos."
            )
        case .problemRemoteDisabledTitle:
            return LocalizedEntry(
                zhHans: "服务端还没打开远程转码",
                en: "Remote transcoding is turned off on the server",
                de: "Ferntranskodierung ist auf dem Server deaktiviert",
                es: "La transcodificación remota no está activada en el servidor"
            )
        case .problemRemoteDisabledDetail:
            return LocalizedEntry(
                zhHans: "在 movieclaw 网页「应用 → 远程转码」打开开关后会自动连上（每分钟重试一次）。",
                en: "Turn it on in \"Apps → Remote transcoding\" on the movieclaw web app to connect automatically (retried every minute).",
                de: "Aktiviere den Schalter im movieclaw-Web unter „Apps → Ferntranskodierung“, dann wird automatisch verbunden (Versuch jede Minute).",
                es: "Actívala en «Aplicaciones → Transcodificación remota» en la web de movieclaw para conectar automáticamente (se reintenta cada minuto)."
            )
        case .problemCooldownTitle:
            return LocalizedEntry(
                zhHans: "暂停接单，正在自检",
                en: "Paused for self-check",
                de: "Pausiert zur Selbstprüfung",
                es: "En pausa para autocomprobación"
            )
        case .problemCoreRecoveringTitle:
            return LocalizedEntry(
                zhHans: "转码内核异常退出，正在自动恢复",
                en: "Transcoding core exited unexpectedly, recovering automatically",
                de: "Transkodierungskern unerwartet beendet, automatische Wiederherstellung läuft",
                es: "El núcleo de transcodificación se cerró inesperadamente, recuperando automáticamente"
            )
        case .problemCoreRecoveringSuffix:
            return LocalizedEntry(
                zhHans: "菜单栏 App 不受影响，恢复后会自动重新连上 NAS。",
                en: "The menu bar app is unaffected and will reconnect to the NAS automatically.",
                de: "Die Menüleisten-App ist nicht betroffen und verbindet sich danach automatisch wieder mit dem NAS.",
                es: "La aplicación de la barra de menús no se ve afectada y se reconectará al NAS automáticamente."
            )
        case .problemCoreCrashLoopTitle:
            return LocalizedEntry(
                zhHans: "转码内核反复崩溃，已停止自动重启",
                en: "Transcoding core kept crashing; automatic restart stopped",
                de: "Transkodierungskern stürzt wiederholt ab; automatischer Neustart gestoppt",
                es: "El núcleo de transcodificación falló repetidamente; se detuvo el reinicio automático"
            )
        case .problemCoreCrashLoopSuffix:
            return LocalizedEntry(
                zhHans: "可能是 ffmpeg 或系统环境出了问题；把诊断信息发给开发者能帮忙定位。",
                en: "There may be an issue with ffmpeg or your system environment; sharing diagnostics can help pinpoint it.",
                de: "Möglicherweise liegt ein Problem mit ffmpeg oder der Systemumgebung vor; die Diagnoseinfos helfen bei der Fehlersuche.",
                es: "Puede haber un problema con ffmpeg o el entorno del sistema; compartir el diagnóstico ayudará a localizarlo."
            )
        case .problemFFmpegUnusableTitle:
            return LocalizedEntry(
                zhHans: "ffmpeg 不可用",
                en: "ffmpeg is unavailable",
                de: "ffmpeg ist nicht verfügbar",
                es: "ffmpeg no está disponible"
            )

        case .explanationStarting:
            return LocalizedEntry(
                zhHans: "几秒后就能开始播放。",
                en: "Playback will start in a few seconds.",
                de: "Die Wiedergabe startet in wenigen Sekunden.",
                es: "La reproducción comenzará en unos segundos."
            )
        case .explanationViewerPaused:
            return LocalizedEntry(
                zhHans: "继续播放后接着转。",
                en: "Transcoding will continue when playback resumes.",
                de: "Die Transkodierung wird fortgesetzt, sobald weiter abgespielt wird.",
                es: "La transcodificación continuará al reanudar la reproducción."
            )
        case .explanationAhead:
            return LocalizedEntry(
                zhHans: "已经领先观众一两分钟，先歇一会儿，播放追上来就接着转。",
                en: "Buffered a couple of minutes ahead; resting until playback catches up.",
                de: "Ein bis zwei Minuten im Voraus gepuffert; pausiert, bis die Wiedergabe aufholt.",
                es: "Con uno o dos minutos de ventaja; descansando hasta que la reproducción avance."
            )
        case .explanationTight:
            return LocalizedEntry(
                zhHans: "转码速度刚够跟上播放，Mac 再忙一点就可能缓冲。",
                en: "Transcoding is barely keeping pace with playback; extra load on this Mac may cause buffering.",
                de: "Die Transkodierung hält gerade so mit; bei höherer Auslastung des Mac kann es puffern.",
                es: "La velocidad apenas alcanza a la reproducción; si el Mac tiene más carga podría haber pausas."
            )
        case .explanationLagging:
            return LocalizedEntry(
                zhHans: "转码比播放慢，观众会遇到缓冲。关掉占用显卡的程序，或在设置里把「同时转码」调低。",
                en: "Transcoding is slower than playback, causing buffering. Close GPU-heavy apps or lower \"Concurrent jobs\" in settings.",
                de: "Die Transkodierung ist langsamer als die Wiedergabe, es kommt zu Pufferung. Schließe GPU-lastige Apps oder reduziere „Gleichzeitige Aufgaben“ in den Einstellungen.",
                es: "La transcodificación es más lenta que la reproducción y habrá pausas. Cierra apps que usen la GPU o reduce «Tareas simultáneas» en ajustes."
            )

        case .historyFailed:
            return LocalizedEntry(zhHans: "失败", en: "Failed", de: "Fehlgeschlagen", es: "Error")
        case .historyFinished:
            return LocalizedEntry(zhHans: "整部转完", en: "Completed", de: "Vollständig transkodiert", es: "Completado")
        case .historyUnderOneMinute:
            return LocalizedEntry(
                zhHans: "转出不到 1 分钟的片子",
                en: "Transcoded under 1 min",
                de: "Unter 1 Min. transkodiert",
                es: "Menos de 1 min transcodificado"
            )

        case .encoderCopy:
            return LocalizedEntry(
                zhHans: "原样转发，不重新编码",
                en: "Direct stream, no re-encoding",
                de: "Direkt-Stream ohne Neukodierung",
                es: "Transmisión directa, sin recodificar"
            )
        case .relativeJustNow:
            return LocalizedEntry(zhHans: "刚刚", en: "Just now", de: "Gerade eben", es: "Ahora mismo")
        case .relativeYesterday:
            return LocalizedEntry(zhHans: "昨天", en: "Yesterday", de: "Gestern", es: "Ayer")

        case .panelRecoveryTooltip:
            return LocalizedEntry(
                zhHans: "转码内核出过问题（崩溃、卡死或内存过高），已自动重启恢复，菜单栏 App 没有受影响。详情见日志里带「[内核]」的行。",
                en: "The transcoding core encountered an issue (crash, hang, or high memory) and restarted automatically without affecting the menu bar app. Check the log for details.",
                de: "Der Transkodierungskern hatte ein Problem (Absturz, Hänger oder hoher Speicherverbrauch) und wurde automatisch neu gestartet, ohne die Menüleisten-App zu beeinträchtigen. Details stehen im Protokoll.",
                es: "El núcleo de transcodificación tuvo un problema (fallo, bloqueo o uso alto de memoria) y se reinició automáticamente sin afectar a la app de la barra de menús. Consulta el registro para más detalles."
            )
        case .panelSettingsTooltip:
            return LocalizedEntry(
                zhHans: "设置…（⌘,）",
                en: "Settings… (⌘,)",
                de: "Einstellungen … (⌘,)",
                es: "Ajustes… (⌘,)"
            )
        case .panelMoreTooltip:
            return LocalizedEntry(zhHans: "更多", en: "More", de: "Mehr", es: "Más")
        case .panelQuitTooltip:
            return LocalizedEntry(
                zhHans: "退出 MovieClaw 转码器（⌘Q）",
                en: "Quit MovieClaw Transcoder (⌘Q)",
                de: "MovieClaw Transcoder beenden (⌘Q)",
                es: "Salir de MovieClaw Transcoder (⌘Q)"
            )
        case .summaryCountCaption:
            return LocalizedEntry(
                zhHans: "今天转码",
                en: "Jobs today",
                de: "Heute transkodiert",
                es: "Tareas de hoy"
            )
        case .summaryMediaCaption:
            return LocalizedEntry(
                zhHans: "转出的片子时长",
                en: "Media output",
                de: "Ausgabedauer",
                es: "Duración generada"
            )
        case .summaryNoFailuresValue:
            return LocalizedEntry(zhHans: "都顺利", en: "All good", de: "Alles ok", es: "Todo bien")
        case .summaryNoFailuresCaption:
            return LocalizedEntry(zhHans: "没有失败", en: "No failures", de: "Keine Fehler", es: "Sin fallos")
        case .summaryFailuresCaption:
            return LocalizedEntry(zhHans: "失败", en: "Failed", de: "Fehlgeschlagen", es: "Fallos")
        case .emptyStateTitle:
            return LocalizedEntry(
                zhHans: "准备就绪，等待任务",
                en: "Ready and waiting for jobs",
                de: "Bereit und wartet auf Aufgaben",
                es: "Listo y esperando tareas"
            )
        case .emptyStateDetail:
            return LocalizedEntry(
                zhHans: "有人用 movieclaw 播放需要转码的片子时，任务会自动派给这台 Mac。",
                en: "When someone plays media on movieclaw that needs transcoding, jobs are sent to this Mac automatically.",
                de: "Wenn jemand in movieclaw Medien abspielt, die transkodiert werden müssen, wird die Aufgabe automatisch an diesen Mac gesendet.",
                es: "Cuando alguien reproduzca en movieclaw contenido que requiera transcodificación, la tarea se enviará automáticamente a este Mac."
            )
        case .historyHeading:
            return LocalizedEntry(zhHans: "最近", en: "Recent", de: "Zuletzt", es: "Recientes")
        case .gaugeTranscodeCPU:
            return LocalizedEntry(zhHans: "转码 CPU", en: "Transcode CPU", de: "Transkodierungs-CPU", es: "CPU de transcodificación")
        case .gaugeTranscodeMemory:
            return LocalizedEntry(zhHans: "转码内存", en: "Transcode memory", de: "Transkodierungsspeicher", es: "Memoria de transcodificación")

        // Settings window & panes
        case .onboardingWindowTitle:
            return LocalizedEntry(
                zhHans: "连接到 movieclaw",
                en: "Connect to movieclaw",
                de: "Mit movieclaw verbinden",
                es: "Conectar con movieclaw"
            )
        case .alertBusyRestartTitle:
            return LocalizedEntry(
                zhHans: "正在转码，现在应用会中断任务",
                en: "Transcoding in progress — applying now will interrupt active jobs",
                de: "Transkodierung läuft – jetzt anwenden unterbricht laufende Aufgaben",
                es: "Transcodificando ahora: aplicar el cambio interrumpirá las tareas activas"
            )
        case .alertApplyNow:
            return LocalizedEntry(zhHans: "立即应用", en: "Apply now", de: "Jetzt anwenden", es: "Aplicar ahora")
        case .alertDisconnectReconfigureTitle:
            return LocalizedEntry(
                zhHans: "断开并重新配置？",
                en: "Disconnect and reconfigure?",
                de: "Trennen und neu konfigurieren?",
                es: "¿Desconectar y volver a configurar?"
            )
        case .alertDisconnectReconfigureDetail:
            return LocalizedEntry(
                zhHans: "这会在服务端注销这台 Mac 的授权，并删除本机保存的地址，需要重新配对才能继续转码。服务器暂时连不上时只清本机，之后可以到网页「设置 → 设备」里注销它。",
                en: "This revokes this Mac's authorization on the server and removes the saved address. You will need to pair again to transcode. If the server is unreachable, local settings are cleared and you can revoke this Mac later under \"Settings → Devices\" on the web.",
                de: "Dadurch wird die Autorisierung dieses Mac auf dem Server widerrufen und die gespeicherte Adresse gelöscht. Zum Transkodieren ist eine erneute Kopplung nötig. Ist der Server nicht erreichbar, werden nur die lokalen Daten gelöscht und du kannst das Gerät später im Web unter „Einstellungen → Geräte“ entfernen.",
                es: "Esto revocará la autorización de este Mac en el servidor y borrará la dirección guardada; tendrás que volver a emparejar para transcodificar. Si el servidor no responde, se borrarán los datos locales y podrás revocarlo después en «Ajustes → Dispositivos» en la web."
            )
        case .alertDisconnectButton:
            return LocalizedEntry(zhHans: "断开", en: "Disconnect", de: "Trennen", es: "Desconectar")
        case .alertCannotContinue:
            return LocalizedEntry(zhHans: "无法继续", en: "Unable to continue", de: "Fortfahren nicht möglich", es: "No se puede continuar")

        case .tabConnection:
            return LocalizedEntry(zhHans: "连接", en: "Connection", de: "Verbindung", es: "Conexión")
        case .connectionOpenWeb:
            return LocalizedEntry(zhHans: "打开网页", en: "Open web app", de: "Web-App öffnen", es: "Abrir web")
        case .connectionServerSection:
            return LocalizedEntry(zhHans: "服务器", en: "Server", de: "Server", es: "Servidor")
        case .connectionThisMacSection:
            return LocalizedEntry(zhHans: "这台 Mac", en: "This Mac", de: "Dieser Mac", es: "Este Mac")
        case .connectionName:
            return LocalizedEntry(zhHans: "名称", en: "Name", de: "Name", es: "Nombre")
        case .connectionLanguage:
            return LocalizedEntry(zhHans: "语言", en: "Language", de: "Sprache", es: "Idioma")
        case .settingsLanguageFollowSystem:
            return LocalizedEntry(zhHans: "跟随系统", en: "Follow system", de: "Wie System", es: "Seguir al sistema")
        case .connectionAutoConnect:
            return LocalizedEntry(
                zhHans: "启动后自动连接",
                en: "Connect automatically on launch",
                de: "Beim Start automatisch verbinden",
                es: "Conectar automáticamente al abrir"
            )
        case .connectionLaunchAtLogin:
            return LocalizedEntry(
                zhHans: "开机时自动启动",
                en: "Launch at login",
                de: "Bei der Anmeldung starten",
                es: "Abrir al iniciar sesión"
            )
        case .connectionMachineNote:
            return LocalizedEntry(
                zhHans: "名称会显示在网页的设备列表和播放活动里。改名会重新连接一次。开机自启动还会在 App 意外退出后自动把它重新打开。",
                en: "The name appears in the device list and playback activity on the web. Renaming reconnects once. Launch at login also reopens the app automatically if it quits unexpectedly.",
                de: "Der Name erscheint im Web in der Geräteliste und bei Wiedergabeaktivitäten. Beim Umbenennen wird einmal neu verbunden. „Bei der Anmeldung starten“ öffnet die App nach einem unerwarteten Beenden auch automatisch neu.",
                es: "El nombre aparece en la lista de dispositivos y en la actividad de reproducción en la web. Cambiarlo reconectará una vez. Abrir al iniciar sesión también vuelve a abrir la app automáticamente si se cierra de forma inesperada."
            )
        case .connectionOpenLoginItems:
            return LocalizedEntry(
                zhHans: "打开「登录项」设置",
                en: "Open Login Items settings",
                de: "Anmeldeobjekte öffnen",
                es: "Abrir ajustes de ítems de inicio"
            )
        case .connectionResetButton:
            return LocalizedEntry(
                zhHans: "断开并重新配置…",
                en: "Disconnect and reconfigure…",
                de: "Trennen und neu konfigurieren …",
                es: "Desconectar y reconfigurar…"
            )
        case .connectionPairedNotConnected:
            return LocalizedEntry(
                zhHans: "已配对，未连接",
                en: "Paired, not connected",
                de: "Gekoppelt, nicht verbunden",
                es: "Emparejado, sin conexión"
            )
        case .connectionLoginItemApprovalHint:
            return LocalizedEntry(
                zhHans: "已加入登录项，但还要在「系统设置 → 通用 → 登录项」里允许它。",
                en: "Added to Login Items, but still needs approval in System Settings → General → Login Items.",
                de: "Zu den Anmeldeobjekten hinzugefügt, muss aber noch unter „Systemeinstellungen → Allgemein → Anmeldeobjekte“ erlaubt werden.",
                es: "Añadido a los ítems de inicio, pero aún debes permitirlo en «Ajustes del Sistema → General → Ítems de inicio»."
            )
        case .connectionJustConnected:
            return LocalizedEntry(
                zhHans: "刚刚连上",
                en: "Connected just now",
                de: "Gerade verbunden",
                es: "Conectado hace un momento"
            )
        case .connectionLaunchAtLoginErrorTitle:
            return LocalizedEntry(
                zhHans: "没能修改开机自启动",
                en: "Could not change Launch at Login",
                de: "Autostart bei Anmeldung konnte nicht geändert werden",
                es: "No se pudo cambiar el inicio automático"
            )

        case .tabTranscode:
            return LocalizedEntry(zhHans: "转码", en: "Transcode", de: "Transkodierung", es: "Transcodificación")
        case .transcodeSourceManaged:
            return LocalizedEntry(
                zhHans: "Jellyfin-ffmpeg（推荐）",
                en: "Jellyfin-ffmpeg (recommended)",
                de: "Jellyfin-ffmpeg (empfohlen)",
                es: "Jellyfin-ffmpeg (recomendado)"
            )
        case .transcodeSourceCustom:
            return LocalizedEntry(zhHans: "自定义", en: "Custom", de: "Eigene", es: "Personalizado")
        case .transcodeSourceRow:
            return LocalizedEntry(zhHans: "来源", en: "Source", de: "Quelle", es: "Origen")
        case .transcodeChooseButton:
            return LocalizedEntry(zhHans: "选择…", en: "Choose…", de: "Auswählen …", es: "Elegir…")
        case .transcodePathRow:
            return LocalizedEntry(zhHans: "路径", en: "Path", de: "Pfad", es: "Ruta")
        case .transcodePathNotSelected:
            return LocalizedEntry(zhHans: "未选择", en: "Not selected", de: "Nicht ausgewählt", es: "Sin seleccionar")
        case .transcodeHardwareSection:
            return LocalizedEntry(zhHans: "硬件编码", en: "Hardware encoding", de: "Hardwarekodierung", es: "Codificación por hardware")
        case .transcodeHardwareNote:
            return LocalizedEntry(
                zhHans: "检测的是当前使用的 ffmpeg，连接时会上报给 movieclaw。",
                en: "Detected from the active ffmpeg binary and reported to movieclaw upon connecting.",
                de: "Erkannt anhand des aktuell verwendeten ffmpeg und beim Verbinden an movieclaw gemeldet.",
                es: "Detectado en el ffmpeg activo y enviado a movieclaw al conectar."
            )
        case .transcodeConcurrencySection:
            return LocalizedEntry(zhHans: "并发", en: "Concurrency", de: "Parallelität", es: "Concurrencia")
        case .transcodeMaxJobsRow:
            return LocalizedEntry(
                zhHans: "同时转码",
                en: "Concurrent jobs",
                de: "Gleichzeitige Aufgaben",
                es: "Tareas simultáneas"
            )
        case .transcodeConcurrencyNote:
            return LocalizedEntry(
                zhHans: "上限保存在服务器，与网页同步。降低上限不打断当前任务；连接服务器后可调整。",
                en: "The limit is saved on the server and synced with the web app. Lowering it will not interrupt running jobs; connect to adjust.",
                de: "Das Limit wird auf dem Server gespeichert und mit dem Web synchronisiert. Ein Verringern unterbricht laufende Aufgaben nicht; nach dem Verbinden anpassbar.",
                es: "El límite se guarda en el servidor y se sincroniza con la web. Reducirlo no interrumpe las tareas en curso; conéctate para ajustarlo."
            )
        case .transcodeDetecting:
            return LocalizedEntry(zhHans: "正在检测…", en: "Detecting…", de: "Wird geprüft …", es: "Detectando…")
        case .transcodeCodecSupported:
            return LocalizedEntry(
                zhHans: "VideoToolbox 硬件编码",
                en: "VideoToolbox hardware encoding",
                de: "VideoToolbox-Hardwarekodierung",
                es: "Codificación por hardware VideoToolbox"
            )
        case .transcodeCodecUnsupported:
            return LocalizedEntry(zhHans: "不支持", en: "Not supported", de: "Nicht unterstützt", es: "No compatible")
        case .transcodeChoosePanelMessage:
            return LocalizedEntry(
                zhHans: "选择带 VideoToolbox 的 ffmpeg 可执行文件",
                en: "Choose an ffmpeg executable with VideoToolbox support",
                de: "Wähle eine ausführbare ffmpeg-Datei mit VideoToolbox-Unterstützung",
                es: "Elige un ejecutable de ffmpeg compatible con VideoToolbox"
            )
        case .transcodeInvalidFFmpegTitle:
            return LocalizedEntry(
                zhHans: "这个 ffmpeg 不能用",
                en: "This ffmpeg cannot be used",
                de: "Dieses ffmpeg kann nicht verwendet werden",
                es: "Este ffmpeg no se puede usar"
            )

        case .tabAbout:
            return LocalizedEntry(zhHans: "关于", en: "About", de: "Über", es: "Acerca de")
        case .aboutTagline:
            return LocalizedEntry(
                zhHans: "用这台 Mac 的硬件为 movieclaw 转码",
                en: "Hardware transcoding for movieclaw powered by this Mac",
                de: "Hardware-Transkodierung für movieclaw auf diesem Mac",
                es: "Transcodificación por hardware para movieclaw con este Mac"
            )
        case .aboutVersionRow:
            return LocalizedEntry(zhHans: "版本", en: "Version", de: "Version", es: "Versión")
        case .aboutSystemRow:
            return LocalizedEntry(zhHans: "系统", en: "System", de: "System", es: "Sistema")
        case .aboutManageDevicesButton:
            return LocalizedEntry(
                zhHans: "在网页中管理设备",
                en: "Manage devices on the web",
                de: "Geräte im Web verwalten",
                es: "Gestionar dispositivos en la web"
            )
        case .aboutFootnote:
            return LocalizedEntry(
                zhHans: "连接密钥保存在这台 Mac 的钥匙串里，任何界面都不会显示。要停用这台 Mac，在网页「设置 → 设备」里吊销即可。诊断信息已脱敏，可以直接贴到 issue 里。",
                en: "The connection key is stored in this Mac's Keychain and never shown in any UI. To disable this Mac, revoke it under \"Settings → Devices\" on the web. Diagnostics are redacted and safe to paste into an issue.",
                de: "Der Verbindungsschlüssel liegt im Schlüsselbund dieses Mac und wird nirgendwo angezeigt. Um diesen Mac zu deaktivieren, widerrufe ihn im Web unter „Einstellungen → Geräte“. Diagnoseinfos sind geschwärzt und können direkt in ein Issue eingefügt werden.",
                es: "La clave de conexión se guarda en el llavero de este Mac y nunca se muestra en pantalla. Para desactivar este Mac, revócalo en «Ajustes → Dispositivos» en la web. El diagnóstico está anonimizado y se puede pegar directamente en un issue."
            )

        // Onboarding
        case .onboardingStepConnect:
            return LocalizedEntry(zhHans: "连接", en: "Connect", de: "Verbinden", es: "Conectar")
        case .onboardingStepApprove:
            return LocalizedEntry(zhHans: "批准", en: "Approve", de: "Freigeben", es: "Aprobar")
        case .onboardingStepDone:
            return LocalizedEntry(zhHans: "完成", en: "Done", de: "Fertig", es: "Listo")
        case .onboardingRescan:
            return LocalizedEntry(zhHans: "重新查找", en: "Scan again", de: "Erneut suchen", es: "Buscar de nuevo")
        case .onboardingLANHeading:
            return LocalizedEntry(
                zhHans: "局域网中的 movieclaw",
                en: "movieclaw on your local network",
                de: "movieclaw im lokalen Netzwerk",
                es: "movieclaw en tu red local"
            )
        case .onboardingAddressAccessibility:
            return LocalizedEntry(
                zhHans: "movieclaw 地址",
                en: "movieclaw address",
                de: "movieclaw-Adresse",
                es: "Dirección de movieclaw"
            )
        case .onboardingManualSection:
            return LocalizedEntry(
                zhHans: "或者手动填写地址",
                en: "Or enter an address manually",
                de: "Oder Adresse manuell eingeben",
                es: "O introduce la dirección manualmente"
            )
        case .onboardingAddressRow:
            return LocalizedEntry(zhHans: "地址", en: "Address", de: "Adresse", es: "Dirección")
        case .onboardingMacNameAccessibility:
            return LocalizedEntry(
                zhHans: "这台 Mac 的名称",
                en: "This Mac's name",
                de: "Name dieses Mac",
                es: "Nombre de este Mac"
            )
        case .onboardingNameNote:
            return LocalizedEntry(
                zhHans: "会显示在网页的设备列表和播放活动里。",
                en: "Shown in the device list and playback activity on the web.",
                de: "Wird im Web in der Geräteliste und bei Wiedergabeaktivitäten angezeigt.",
                es: "Se mostrará en la lista de dispositivos y en la actividad de reproducción en la web."
            )
        case .onboardingVerifyCodeCaption:
            return LocalizedEntry(
                zhHans: "在网页上核对这个配对码",
                en: "Verify this pairing code on the web",
                de: "Diesen Kopplungscode im Web abgleichen",
                es: "Verifica este código de emparejamiento en la web"
            )
        case .onboardingPairingFootnote:
            return LocalizedEntry(
                zhHans: "配对码本身不是密钥，即使被别人看到也拿不到任何权限；批准后连接密钥直接存进这台 Mac 的钥匙串。",
                en: "The pairing code itself is not a secret and grants no access if seen; once approved, the connection key is saved directly in this Mac's Keychain.",
                de: "Der Kopplungscode selbst ist kein Schlüssel und gewährt Dritten keinen Zugriff; nach der Freigabe wird der Verbindungsschlüssel direkt im Schlüsselbund dieses Mac gespeichert.",
                es: "El código de emparejamiento no es una clave secreta y no otorga permisos aunque alguien lo vea; tras aprobarlo, la clave de conexión se guarda directamente en el llavero de este Mac."
            )
        case .onboardingDoneDetail:
            return LocalizedEntry(
                zhHans: "之后打开 App 会自动连接，不需要再来这里。点菜单栏图标可以随时看转码状态。",
                en: "The app will connect automatically next time you open it. Click the menu bar icon anytime to check transcoding status.",
                de: "Beim nächsten Öffnen verbindet sich die App automatisch. Klicke jederzeit auf das Menüleisten-Symbol, um den Transkodierungsstatus zu sehen.",
                es: "La próxima vez que abras la app se conectará automáticamente. Haz clic en el icono de la barra de menús cuando quieras ver el estado."
            )
        case .onboardingFindSubtitle:
            return LocalizedEntry(
                zhHans: "选择局域网里找到的 movieclaw，或者手动填写地址。转码要来回传输大量视频分片，内网直连最快也最稳。",
                en: "Select a movieclaw server found on your local network, or enter its address manually. Transcoding transfers large video segments, so a direct LAN connection is fastest and most reliable.",
                de: "Wähle einen im lokalen Netzwerk gefundenen movieclaw-Server oder gib die Adresse manuell ein. Beim Transkodieren werden viele Videosegmente übertragen – eine direkte LAN-Verbindung ist am schnellsten und stabilsten.",
                es: "Elige un servidor movieclaw encontrado en tu red local o escribe su dirección manualmente. La transcodificación transfiere muchos segmentos de vídeo, por lo que una conexión directa en red local es la más rápida y estable."
            )
        case .onboardingConnectAndPairButton:
            return LocalizedEntry(
                zhHans: "连接并配对",
                en: "Connect and pair",
                de: "Verbinden und koppeln",
                es: "Conectar y emparejar"
            )
        case .onboardingConnectingButton:
            return LocalizedEntry(zhHans: "正在连接…", en: "Connecting…", de: "Verbindet …", es: "Conectando…")
        case .onboardingApproveTitle:
            return LocalizedEntry(
                zhHans: "在网页上批准这台 Mac",
                en: "Approve this Mac on the web",
                de: "Diesen Mac im Web freigeben",
                es: "Aprueba este Mac en la web"
            )
        case .onboardingApproveSubtitle:
            return LocalizedEntry(
                zhHans: "浏览器已打开批准页。用管理员账号核对下面的配对码并批准（转码器只能由管理员批准）。",
                en: "The approval page has opened in your browser. Sign in as an administrator, verify the pairing code below, and approve it (transcoders can only be approved by an administrator).",
                de: "Die Freigabeseite wurde im Browser geöffnet. Prüfe den folgenden Kopplungscode mit einem Administrator-Konto und gib ihn frei (Transcoder können nur von Administratoren freigegeben werden).",
                es: "Se ha abierto la página de aprobación en tu navegador. Con una cuenta de administrador, comprueba el código siguiente y apruébalo (los transcodificadores solo puede aprobarlos un administrador)."
            )
        case .onboardingDoneHeading:
            return LocalizedEntry(zhHans: "一切就绪", en: "All set", de: "Alles bereit", es: "Todo listo")
        case .onboardingDoneSubtitle:
            return LocalizedEntry(
                zhHans: "这台 Mac 已经可以为 movieclaw 转码了。",
                en: "This Mac is now ready to transcode for movieclaw.",
                de: "Dieser Mac ist jetzt bereit, für movieclaw zu transkodieren.",
                es: "Este Mac ya está listo para transcodificar para movieclaw."
            )
        case .onboardingDiscovering:
            return LocalizedEntry(
                zhHans: "正在局域网中查找…",
                en: "Scanning local network…",
                de: "Suche im lokalen Netzwerk …",
                es: "Buscando en la red local…"
            )
        case .onboardingNotFound:
            return LocalizedEntry(
                zhHans: "没有找到。跨网段、开了 VPN，或 Docker 部署没有映射 UDP 7359 时都会找不到，直接在下面填地址即可。",
                en: "No servers found. Discovery won't work across subnets, over VPN, or when UDP port 7359 isn't mapped in Docker — just enter the address below.",
                de: "Nichts gefunden. Über Subnetze hinweg, mit aktivem VPN oder ohne gemappten UDP-Port 7359 in Docker funktioniert die Suche nicht – gib die Adresse einfach unten ein.",
                es: "No se encontró ninguno. Entre distintas subredes, con VPN activa o si Docker no expone el puerto UDP 7359 no aparecerá; escribe la dirección directamente abajo."
            )
        case .onboardingEmptyAddressError:
            return LocalizedEntry(
                zhHans: "先选一台 movieclaw，或者手动填写地址。",
                en: "Select a movieclaw server first, or enter its address manually.",
                de: "Wähle zuerst einen movieclaw-Server aus oder gib eine Adresse manuell ein.",
                es: "Selecciona primero un servidor movieclaw o introduce su dirección manualmente."
            )
        case .onboardingTimeoutError:
            return LocalizedEntry(
                zhHans: "配对超时：有效期内没有等到批准，请重新发起。",
                en: "Pairing timed out before approval was received. Please try again.",
                de: "Zeitüberschreitung bei der Kopplung: Innerhalb der Gültigkeitsdauer erfolgte keine Freigabe. Bitte erneut starten.",
                es: "Tiempo de emparejamiento agotado: no se aprobó dentro del plazo. Vuelve a intentarlo."
            )
        case .onboardingCodeExpired:
            return LocalizedEntry(
                zhHans: "配对码已过期",
                en: "Pairing code expired",
                de: "Kopplungscode abgelaufen",
                es: "El código de emparejamiento ha caducado"
            )
        case .onboardingInsecureHTTPTitle:
            return LocalizedEntry(
                zhHans: "确认使用内网 HTTP？",
                en: "Use unencrypted HTTP on local network?",
                de: "Unverschlüsseltes HTTP im lokalen Netz verwenden?",
                es: "¿Usar HTTP sin cifrar en la red local?"
            )
        case .onboardingInsecureHTTPDetail:
            return LocalizedEntry(
                zhHans: "HTTP 只适合可信内网：源视频、转码分片和控制消息都不会加密。请确认这个地址没有暴露到公网或不可信网络。",
                en: "HTTP is only suitable for a trusted local network: source video, transcoded segments, and control messages will not be encrypted. Make sure this address is not exposed to the public internet or untrusted networks.",
                de: "HTTP eignet sich nur für ein vertrauenswürdiges lokales Netzwerk: Quellvideos, transkodierte Segmente und Steuernachrichten werden nicht verschlüsselt. Stelle sicher, dass diese Adresse nicht über das Internet oder unsichere Netze erreichbar ist.",
                es: "HTTP solo es adecuado para una red local de confianza: el vídeo original, los segmentos transcodificados y los mensajes de control viajarán sin cifrar. Asegúrate de que esta dirección no esté expuesta a internet ni a redes no confiables."
            )
        case .onboardingContinueHTTPButton:
            return LocalizedEntry(
                zhHans: "继续使用 HTTP",
                en: "Continue with HTTP",
                de: "Mit HTTP fortfahren",
                es: "Continuar con HTTP"
            )

        // FFmpeg status bar
        case .ffmpegUpdateCancelledDetail:
            return LocalizedEntry(
                zhHans: "更新已取消，仍在使用当前版本。",
                en: "Update cancelled; still using the current version.",
                de: "Update abgebrochen; die aktuelle Version wird weiter verwendet.",
                es: "Actualización cancelada; se sigue usando la versión actual."
            )
        case .ffmpegManagedDetail:
            return LocalizedEntry(
                zhHans: "由本 App 下载和管理，校验过硬件编码能力。",
                en: "Downloaded and managed by this app, with hardware encoding verified.",
                de: "Von dieser App heruntergeladen, verwaltet und auf Hardwarekodierung geprüft.",
                es: "Descargado y gestionado por esta app, con codificación por hardware verificada."
            )
        case .ffmpegCheckUpdatesButton:
            return LocalizedEntry(
                zhHans: "检查更新",
                en: "Check for updates",
                de: "Nach Updates suchen",
                es: "Buscar actualizaciones"
            )
        case .ffmpegDownloadCancelledTitle:
            return LocalizedEntry(
                zhHans: "下载已取消",
                en: "Download cancelled",
                de: "Download abgebrochen",
                es: "Descarga cancelada"
            )
        case .ffmpegNotDownloadedTitle:
            return LocalizedEntry(
                zhHans: "还没有下载 Jellyfin-ffmpeg",
                en: "Jellyfin-ffmpeg not downloaded yet",
                de: "Jellyfin-ffmpeg noch nicht heruntergeladen",
                es: "Jellyfin-ffmpeg aún no se ha descargado"
            )
        case .ffmpegNotDownloadedDetail:
            return LocalizedEntry(
                zhHans: "硬件转码需要带 VideoToolbox 的 Jellyfin-ffmpeg，从 Jellyfin 官方下载。",
                en: "Hardware transcoding requires Jellyfin-ffmpeg with VideoToolbox, downloaded from official Jellyfin releases.",
                de: "Für die Hardware-Transkodierung wird Jellyfin-ffmpeg mit VideoToolbox benötigt (Download von der offiziellen Jellyfin-Seite).",
                es: "La transcodificación por hardware requiere Jellyfin-ffmpeg con VideoToolbox, descargado desde la publicación oficial de Jellyfin."
            )
        case .ffmpegCheckingTitle:
            return LocalizedEntry(
                zhHans: "正在检查 Jellyfin 官方版本",
                en: "Checking official Jellyfin releases",
                de: "Offizielle Jellyfin-Versionen werden geprüft",
                es: "Comprobando versiones oficiales de Jellyfin"
            )
        case .ffmpegInstallingDetail:
            return LocalizedEntry(
                zhHans: "校验 SHA-256 与硬件编码能力，不会写入 NAS 媒体目录。",
                en: "Verifying SHA-256 checksum and hardware encoding; never writes to NAS media folders.",
                de: "Prüft SHA-256 und Hardwarekodierung; schreibt niemals in NAS-Medienordner.",
                es: "Verificando suma SHA-256 y codificación por hardware; no escribe en carpetas multimedia del NAS."
            )
        case .ffmpegReadyDetail:
            return LocalizedEntry(
                zhHans: "已完成 SHA-256 与硬件编码能力校验。",
                en: "SHA-256 checksum and hardware encoding verified.",
                de: "SHA-256-Prüfsumme und Hardwarekodierung bestätigt.",
                es: "Suma SHA-256 y codificación por hardware verificadas."
            )
        case .ffmpegFailedTitle:
            return LocalizedEntry(
                zhHans: "Jellyfin-ffmpeg 处理失败",
                en: "Jellyfin-ffmpeg operation failed",
                de: "Verarbeitung von Jellyfin-ffmpeg fehlgeschlagen",
                es: "Error al procesar Jellyfin-ffmpeg"
            )
        case .ffmpegWaitingJobsTitle:
            return LocalizedEntry(
                zhHans: "等当前转码任务结束后开始更新",
                en: "Waiting for current transcoding jobs to finish before updating",
                de: "Update startet nach Abschluss der laufenden Transkodierungen",
                es: "Esperando a que terminen las tareas actuales para actualizar"
            )
        case .ffmpegWaitingJobsDetail:
            return LocalizedEntry(
                zhHans: "已暂停接收新任务，手上的任务转完就开始。",
                en: "Paused new jobs; update will begin once active jobs complete.",
                de: "Neue Aufgaben sind pausiert; das Update startet, sobald die aktuellen fertig sind.",
                es: "Se pausaron las nuevas tareas; la actualización empezará al terminar las actuales."
            )

        default:
            return nil
        }
    }
    // swiftlint:enable cyclomatic_complexity function_body_length

    // MARK: - Parameterized UI Formatting

    static func menuBarTooltip(stateTitle: String, locale: AppLocale = I18n.locale) -> String {
        format(LocalizedEntry(
            zhHans: "MovieClaw 转码器：\(stateTitle)",
            en: "MovieClaw Transcoder: \(stateTitle)",
            de: "MovieClaw Transcoder: \(stateTitle)",
            es: "MovieClaw Transcoder: \(stateTitle)"
        ), locale: locale)
    }

    static func statusAccessibility(_ title: String, locale: AppLocale = I18n.locale) -> String {
        format(LocalizedEntry(
            zhHans: "状态：\(title)",
            en: "Status: \(title)",
            de: "Status: \(title)",
            es: "Estado: \(title)"
        ), locale: locale)
    }

    static func speedMultiplier(_ speed: Double, locale: AppLocale = I18n.locale) -> String {
        let rounded = (speed * 10).rounded() / 10
        let number = rounded == rounded.rounded() ? "\(Int(rounded))" : String(format: "%.1f", rounded)
        return format(LocalizedEntry(
            zhHans: "\(number) 倍",
            en: "\(number)×",
            de: "\(number)×",
            es: "\(number)×"
        ), locale: locale)
    }

    static func subtitlePairedWithHost(_ host: String, locale: AppLocale = I18n.locale) -> String {
        format(LocalizedEntry(
            zhHans: "已配对 · \(host)",
            en: "Paired · \(host)",
            de: "Gekoppelt · \(host)",
            es: "Emparejado · \(host)"
        ), locale: locale)
    }

    static func noticeConnectingHost(_ host: String, locale: AppLocale = I18n.locale) -> String {
        format(LocalizedEntry(
            zhHans: "movieclaw：\(host)",
            en: "movieclaw: \(host)",
            de: "movieclaw: \(host)",
            es: "movieclaw: \(host)"
        ), locale: locale)
    }

    static func problemCooldownDetail(
        failures: Int,
        untilTime: String,
        lastError: String?,
        locale: AppLocale = I18n.locale
    ) -> String {
        let lastZH = lastError.map { "\n最近一次：\($0)" } ?? ""
        let lastEN = lastError.map { "\nLast error: \($0)" } ?? ""
        let lastDE = lastError.map { "\nLetzter Fehler: \($0)" } ?? ""
        let lastES = lastError.map { "\nÚltimo error: \($0)" } ?? ""
        return format(LocalizedEntry(
            zhHans: "5 分钟内连续 \(failures) 个任务刚开始就失败，先停止接单并检查 ffmpeg，\(untilTime) 自动恢复。\(lastZH)",
            en: "\(failures) consecutive jobs failed shortly after starting within 5 minutes. Paused new jobs to check ffmpeg; will resume automatically at \(untilTime).\(lastEN)",
            de: "\(failures) Aufgaben in Folge sind innerhalb von 5 Minuten kurz nach dem Start fehlgeschlagen. Neue Aufgaben wurden pausiert und ffmpeg wird geprüft; automatische Fortsetzung um \(untilTime).\(lastDE)",
            es: "\(failures) tareas seguidas fallaron nada más empezar en 5 minutos. Se pausaron las nuevas tareas para comprobar ffmpeg; se reanudará automáticamente a las \(untilTime).\(lastES)"
        ), locale: locale)
    }

    static func recoveryNote(
        count: Int,
        time: String,
        reason: String,
        locale: AppLocale = I18n.locale
    ) -> String {
        let enCount = count == 1 ? "1 time" : "\(count) times"
        let deCount = count == 1 ? "1-mal" : "\(count)-mal"
        let esCount = count == 1 ? "1 vez" : "\(count) veces"
        return format(LocalizedEntry(
            zhHans: "24 小时内自动恢复过 \(count) 次 · 最近 \(time) \(reason)",
            en: "Auto-recovered \(enCount) in 24h · Last at \(time) (\(reason))",
            de: "In 24 Std. \(deCount) automatisch wiederhergestellt · Zuletzt \(time) (\(reason))",
            es: "Recuperado automáticamente \(esCount) en 24 h · Última vez \(time) (\(reason))"
        ), locale: locale)
    }

    static func jobWatched(_ clock: String, locale: AppLocale = I18n.locale) -> String {
        format(LocalizedEntry(
            zhHans: "看到 \(clock)",
            en: "At \(clock)",
            de: "Bei \(clock)",
            es: "En \(clock)"
        ), locale: locale)
    }

    static func jobPreparedTo(_ clock: String, locale: AppLocale = I18n.locale) -> String {
        format(LocalizedEntry(
            zhHans: "已准备到 \(clock)",
            en: "Ready to \(clock)",
            de: "Bereit bis \(clock)",
            es: "Preparado hasta \(clock)"
        ), locale: locale)
    }

    static func jobLiveSpeedTooltip(_ speed: Double, locale: AppLocale = I18n.locale) -> String {
        let number = String(format: "%.1f", speed)
        return format(LocalizedEntry(
            zhHans: "实时转码速度 \(number) 倍（不含暂停）",
            en: "Live transcode speed \(number)× (excluding pauses)",
            de: "Echtzeit-Transkodiertempo \(number)× (ohne Pausen)",
            es: "Velocidad de transcodificación en vivo \(number)× (sin pausas)"
        ), locale: locale)
    }

    static func jobPreparedInMediaTooltip(_ clock: String, locale: AppLocale = I18n.locale) -> String {
        format(LocalizedEntry(
            zhHans: "已准备到片中 \(clock)",
            en: "Buffered up to \(clock) in media",
            de: "Im Video vorbereitet bis \(clock)",
            es: "Preparado hasta el minuto \(clock)"
        ), locale: locale)
    }

    static func jobFallbackTitle(_ prefix: Substring, locale: AppLocale = I18n.locale) -> String {
        format(LocalizedEntry(
            zhHans: "任务 \(prefix)",
            en: "Job \(prefix)",
            de: "Aufgabe \(prefix)",
            es: "Tarea \(prefix)"
        ), locale: locale)
    }

    static func explanationViewerPausedPrepared(_ clock: String, locale: AppLocale = I18n.locale) -> String {
        format(LocalizedEntry(
            zhHans: "后面的画面已经准备到 \(clock)，继续播放不用等。",
            en: "Buffered ahead to \(clock), so playback can resume without waiting.",
            de: "Bereits bis \(clock) vorbereitet – beim Weiterschauen gibt es keine Wartezeit.",
            es: "Ya está preparado hasta \(clock); puedes continuar sin esperar."
        ), locale: locale)
    }

    static func explanationAheadWithLead(_ lead: String, locale: AppLocale = I18n.locale) -> String {
        format(LocalizedEntry(
            zhHans: "已经领先观众 \(lead)，先歇一会儿，播放追上来就接着转。",
            en: "Already \(lead) ahead of the viewer; resting until playback catches up.",
            de: "Bereits \(lead) vor der Wiedergabe; pausiert kurz, bis die Wiedergabe aufholt.",
            es: "Lleva \(lead) de ventaja; descansando un momento hasta que la reproducción avance."
        ), locale: locale)
    }

    static func explanationSmoothWithLead(times: String, lead: String, locale: AppLocale = I18n.locale) -> String {
        format(LocalizedEntry(
            zhHans: "转码比播放快 \(times)，已经领先观众 \(lead)。",
            en: "Transcoding at \(times) playback speed, \(lead) ahead of the viewer.",
            de: "Transkodiert \(times) schneller als die Wiedergabe, bereits \(lead) voraus.",
            es: "Transcodificando \(times) más rápido que la reproducción, con \(lead) de ventaja."
        ), locale: locale)
    }

    static func explanationSmooth(times: String, locale: AppLocale = I18n.locale) -> String {
        format(LocalizedEntry(
            zhHans: "转码比播放快 \(times)，正在提前准备后面的画面。",
            en: "Transcoding at \(times) playback speed, buffering upcoming scenes.",
            de: "Transkodiert \(times) schneller als die Wiedergabe und bereitet kommende Szenen vor.",
            es: "Transcodificando \(times) más rápido que la reproducción, preparando las siguientes escenas."
        ), locale: locale)
    }

    static func cpuGaugeDetail(_ systemPercent: String, locale: AppLocale = I18n.locale) -> String {
        format(LocalizedEntry(
            zhHans: "整机 \(systemPercent)",
            en: "Mac \(systemPercent)",
            de: "Gesamt \(systemPercent)",
            es: "Total \(systemPercent)"
        ), locale: locale)
    }

    static func cpuGaugeTooltip(cores: Int, appPercent: String, locale: AppLocale = I18n.locale) -> String {
        format(LocalizedEntry(
            zhHans: "转码：正在转码的 ffmpeg 占整台 Mac CPU 的比例（\(cores) 个核合计 100%），蓝色是转码，灰色是整机。视频编码在 Apple 芯片的媒体引擎上完成，不计入 CPU。\n本 App 自身（界面 + 转码内核）：\(appPercent)，不算在转码里。",
            en: "Transcode: share of total Mac CPU used by active ffmpeg processes (\(cores) cores = 100%); blue is transcoding, gray is whole Mac. Video encoding runs on Apple Silicon's Media Engine and is not counted in CPU.\nThis app itself (UI + core): \(appPercent), excluded from transcoding.",
            de: "Transkodierung: Anteil der gesamten Mac-CPU durch laufende ffmpeg-Prozesse (\(cores) Kerne = 100 %); Blau ist Transkodierung, Grau das gesamte System. Die Videokodierung läuft auf der Media Engine des Apple-Chips und zählt nicht zur CPU.\nDiese App selbst (UI + Kern): \(appPercent), nicht eingerechnet.",
            es: "Transcodificación: porcentaje total de CPU del Mac usado por ffmpeg (\(cores) núcleos = 100 %); azul es transcodificación y gris todo el Mac. La codificación de vídeo se ejecuta en el motor multimedia de Apple Silicon y no cuenta como CPU.\nEsta app (interfaz + núcleo): \(appPercent), no incluido en transcodificación."
        ), locale: locale)
    }

    static func memoryGaugeDetail(usedGB: String, totalGB: String, locale: AppLocale = I18n.locale) -> String {
        format(LocalizedEntry(
            zhHans: "整机 \(usedGB) / \(totalGB) GB",
            en: "Mac \(usedGB) / \(totalGB) GB",
            de: "Gesamt \(usedGB) / \(totalGB) GB",
            es: "Total \(usedGB) / \(totalGB) GB"
        ), locale: locale)
    }

    static func memoryGaugeTooltip(appMemory: String, locale: AppLocale = I18n.locale) -> String {
        format(LocalizedEntry(
            zhHans: "转码：正在转码的 ffmpeg 用的内存，和「活动监视器」的「内存」一栏同口径。整机：已用 / 总内存。\n本 App 自身（界面 + 转码内核）：\(appMemory)，不算在转码里。",
            en: "Transcode: memory used by active ffmpeg processes, matching Activity Monitor's Memory column. Mac: used / total memory.\nThis app itself (UI + core): \(appMemory), excluded from transcoding.",
            de: "Transkodierung: Speicherverbrauch laufender ffmpeg-Prozesse, analog zur Spalte „Speicher“ in der Aktivitätsanzeige. Gesamt: belegter / gesamter Speicher.\nDiese App selbst (UI + Kern): \(appMemory), nicht eingerechnet.",
            es: "Transcodificación: memoria usada por los procesos ffmpeg activos, igual que la columna Memoria del Monitor de Actividad. Total: memoria usada / total.\nEsta app (interfaz + núcleo): \(appMemory), no incluido en transcodificación."
        ), locale: locale)
    }

    static func historyTranscodedDuration(_ duration: String, locale: AppLocale = I18n.locale) -> String {
        format(LocalizedEntry(
            zhHans: "转出 \(duration)的片子",
            en: "Transcoded \(duration)",
            de: "\(duration) transkodiert",
            es: "\(duration) transcodificados"
        ), locale: locale)
    }

    static func footnoteHardwareCodecs(_ codecsJoined: String, locale: AppLocale = I18n.locale) -> String {
        format(LocalizedEntry(
            zhHans: "硬件编码 \(codecsJoined)",
            en: "Hardware \(codecsJoined)",
            de: "Hardware \(codecsJoined)",
            es: "Hardware \(codecsJoined)"
        ), locale: locale)
    }

    static func encoderHardware(_ codec: String, locale: AppLocale = I18n.locale) -> String {
        format(LocalizedEntry(
            zhHans: "用硬件转成 \(codec)",
            en: "Hardware transcode to \(codec)",
            de: "Per Hardware in \(codec) transkodieren",
            es: "Transcodificar por hardware a \(codec)"
        ), locale: locale)
    }

    static func encoderSoftware(_ raw: String, locale: AppLocale = I18n.locale) -> String {
        format(LocalizedEntry(
            zhHans: "转成 \(raw)",
            en: "Transcode to \(raw)",
            de: "In \(raw) transkodieren",
            es: "Transcodificar a \(raw)"
        ), locale: locale)
    }

    static func durationText(milliseconds: Int64, locale: AppLocale = I18n.locale) -> String {
        let minutes = Double(max(0, milliseconds)) / 60_000
        if minutes >= 60 {
            let hours = (minutes / 6).rounded() / 10
            let number = hours == hours.rounded() ? "\(Int(hours))" : String(format: "%.1f", hours)
            return format(LocalizedEntry(
                zhHans: "\(number) 小时",
                en: "\(number) hr",
                de: "\(number) Std.",
                es: "\(number) h"
            ), locale: locale)
        }
        let mins = Int(minutes.rounded())
        return format(LocalizedEntry(
            zhHans: "\(mins) 分钟",
            en: "\(mins) min",
            de: "\(mins) Min.",
            es: "\(mins) min"
        ), locale: locale)
    }

    static func spanText(milliseconds: Int64, locale: AppLocale = I18n.locale) -> String {
        let seconds = Int(max(0, milliseconds) / 1_000)
        if seconds < 60 {
            return format(LocalizedEntry(
                zhHans: "\(seconds) 秒",
                en: "\(seconds)s",
                de: "\(seconds) Sek.",
                es: "\(seconds) s"
            ), locale: locale)
        }
        let minutes = seconds / 60
        let rest = seconds % 60
        if rest == 0 {
            return format(LocalizedEntry(
                zhHans: "\(minutes) 分钟",
                en: "\(minutes) min",
                de: "\(minutes) Min.",
                es: "\(minutes) min"
            ), locale: locale)
        }
        return format(LocalizedEntry(
            zhHans: "\(minutes) 分 \(rest) 秒",
            en: "\(minutes)m \(rest)s",
            de: "\(minutes) Min. \(rest) Sek.",
            es: "\(minutes) min \(rest) s"
        ), locale: locale)
    }

    static func relativeDateText(
        _ date: Date,
        now: Date,
        calendar: Calendar = .current,
        locale: AppLocale = I18n.locale
    ) -> String {
        let seconds = now.timeIntervalSince(date)
        if seconds < 60 {
            return tr(.relativeJustNow, locale: locale)
        }
        if seconds < 3_600 {
            let mins = Int(seconds / 60)
            return format(LocalizedEntry(
                zhHans: "\(mins) 分钟前",
                en: "\(mins) min ago",
                de: "vor \(mins) Min.",
                es: "hace \(mins) min"
            ), locale: locale)
        }
        if calendar.isDate(date, inSameDayAs: now) {
            let hours = Int(seconds / 3_600)
            return format(LocalizedEntry(
                zhHans: "\(hours) 小时前",
                en: "\(hours) hr ago",
                de: "vor \(hours) Std.",
                es: "hace \(hours) h"
            ), locale: locale)
        }
        if let yesterday = calendar.date(byAdding: .day, value: -1, to: now),
           calendar.isDate(date, inSameDayAs: yesterday) {
            return tr(.relativeYesterday, locale: locale)
        }
        if locale == .zhHans {
            let parts = calendar.dateComponents([.month, .day], from: date)
            return "\(parts.month ?? 0)月\(parts.day ?? 0)日" // i18n-ignore
        }
        let formatter = DateFormatter()
        formatter.calendar = calendar
        formatter.locale = Locale(identifier: locale.rawValue)
        formatter.setLocalizedDateFormatFromTemplate("MMMd")
        return formatter.string(from: date)
    }

    static func summaryCountValue(_ count: Int, locale: AppLocale = I18n.locale) -> String {
        format(LocalizedEntry(
            zhHans: "\(count) 次",
            en: "\(count)",
            de: "\(count)",
            es: "\(count)"
        ), locale: locale)
    }

    static func alertBusyRestartDetail(busy: Int, locale: AppLocale = I18n.locale) -> String {
        let enJobs = busy == 1 ? "1 active job" : "\(busy) active jobs"
        let deJobs = busy == 1 ? "1 laufende Aufgabe" : "\(busy) laufende Aufgaben"
        let esJobs = busy == 1 ? "1 tarea activa" : "\(busy) tareas activas"
        return format(LocalizedEntry(
            zhHans: "这项改动要重启转码服务才能生效，手上的 \(busy) 个任务会被中断。",
            en: "This change requires restarting the transcoding service and will interrupt \(enJobs).",
            de: "Diese Änderung erfordert einen Neustart des Transkodierungsdienstes und unterbricht \(deJobs).",
            es: "Este cambio requiere reiniciar el servicio de transcodificación e interrumpirá \(esJobs)."
        ), locale: locale)
    }

    static func connectedSinceText(minutes: Int, locale: AppLocale = I18n.locale) -> String {
        if minutes < 1 {
            return tr(.connectionJustConnected, locale: locale)
        }
        if minutes < 60 {
            return format(LocalizedEntry(
                zhHans: "已连接 \(minutes) 分钟",
                en: "Connected for \(minutes) min",
                de: "Seit \(minutes) Min. verbunden",
                es: "Conectado desde hace \(minutes) min"
            ), locale: locale)
        }
        let hours = minutes / 60
        let rem = minutes % 60
        if rem == 0 {
            return format(LocalizedEntry(
                zhHans: "已连接 \(hours) 小时",
                en: "Connected for \(hours) hr",
                de: "Seit \(hours) Std. verbunden",
                es: "Conectado desde hace \(hours) h"
            ), locale: locale)
        }
        return format(LocalizedEntry(
            zhHans: "已连接 \(hours) 小时 \(rem) 分",
            en: "Connected for \(hours) hr \(rem) min",
            de: "Seit \(hours) Std. \(rem) Min. verbunden",
            es: "Conectado desde hace \(hours) h \(rem) min"
        ), locale: locale)
    }

    static func transcodeJobsCount(_ limit: Int, locale: AppLocale = I18n.locale) -> String {
        let enText = limit == 1 ? "1 job" : "\(limit) jobs"
        let deText = limit == 1 ? "1 Stream" : "\(limit) Streams"
        let esText = limit == 1 ? "1 tarea" : "\(limit) tareas"
        return format(LocalizedEntry(
            zhHans: "\(limit) 路",
            en: enText,
            de: deText,
            es: esText
        ), locale: locale)
    }

    static func onboardingOpenApprovalPage(host: String, locale: AppLocale = I18n.locale) -> String {
        format(LocalizedEntry(
            zhHans: "打开批准页面（\(host)）",
            en: "Open approval page (\(host))",
            de: "Freigabeseite öffnen (\(host))",
            es: "Abrir página de aprobación (\(host))"
        ), locale: locale)
    }

    static func onboardingConnectedTo(workerID: String, host: String, locale: AppLocale = I18n.locale) -> String {
        format(LocalizedEntry(
            zhHans: "\(workerID) 已连接到 \(host)",
            en: "\(workerID) is connected to \(host)",
            de: "\(workerID) ist mit \(host) verbunden",
            es: "\(workerID) está conectado a \(host)"
        ), locale: locale)
    }

    static func onboardingCannotConnectError(host: String, reason: String, locale: AppLocale = I18n.locale) -> String {
        format(LocalizedEntry(
            zhHans: "连不上 \(host)：\(reason)\n确认地址填写正确、movieclaw 正在运行，然后重试。",
            en: "Could not connect to \(host): \(reason)\nMake sure the address is correct and movieclaw is running, then try again.",
            de: "Keine Verbindung zu \(host): \(reason)\nPrüfe, ob die Adresse stimmt und movieclaw läuft, und versuche es erneut.",
            es: "No se pudo conectar con \(host): \(reason)\nComprueba que la dirección sea correcta y que movieclaw esté en ejecución, y vuelve a intentarlo."
        ), locale: locale)
    }

    static func onboardingWaitingApproval(minutes: Int, seconds: Int, locale: AppLocale = I18n.locale) -> String {
        let sec = String(format: "%02d", seconds)
        return format(LocalizedEntry(
            zhHans: "等待批准 · \(minutes) 分 \(sec) 秒后过期",
            en: "Waiting for approval · Expires in \(minutes)m \(sec)s",
            de: "Wartet auf Freigabe · Läuft in \(minutes) Min. \(sec) Sek. ab",
            es: "Esperando aprobación · Caduca en \(minutes) min \(sec) s"
        ), locale: locale)
    }

    static func ffmpegDownloadingTitle(_ version: String, locale: AppLocale = I18n.locale) -> String {
        format(LocalizedEntry(
            zhHans: "正在下载 Jellyfin-ffmpeg \(version)",
            en: "Downloading Jellyfin-ffmpeg \(version)",
            de: "Jellyfin-ffmpeg \(version) wird heruntergeladen",
            es: "Descargando Jellyfin-ffmpeg \(version)"
        ), locale: locale)
    }

    static func ffmpegInstallingTitle(_ version: String, locale: AppLocale = I18n.locale) -> String {
        format(LocalizedEntry(
            zhHans: "正在校验并安装 \(version)",
            en: "Verifying and installing \(version)",
            de: "\(version) wird geprüft und installiert",
            es: "Verificando e instalando \(version)"
        ), locale: locale)
    }

    static func ffmpegReadyTitle(_ version: String, locale: AppLocale = I18n.locale) -> String {
        format(LocalizedEntry(
            zhHans: "Jellyfin-ffmpeg \(version) 已安装",
            en: "Jellyfin-ffmpeg \(version) installed",
            de: "Jellyfin-ffmpeg \(version) installiert",
            es: "Jellyfin-ffmpeg \(version) instalado"
        ), locale: locale)
    }

    static func ffmpegLatestTitle(_ version: String, locale: AppLocale = I18n.locale) -> String {
        format(LocalizedEntry(
            zhHans: "Jellyfin-ffmpeg \(version) 已是最新版本",
            en: "Jellyfin-ffmpeg \(version) is up to date",
            de: "Jellyfin-ffmpeg \(version) ist auf dem neuesten Stand",
            es: "Jellyfin-ffmpeg \(version) está actualizado"
        ), locale: locale)
    }

    static func systemVersionString(locale: AppLocale = I18n.locale) -> String {
        let os = ProcessInfo.processInfo.operatingSystemVersion
        var version = "\(os.majorVersion).\(os.minorVersion)"
        if os.patchVersion > 0 {
            version += ".\(os.patchVersion)"
        }
        var size = 0
        var build = ""
        if sysctlbyname("kern.osversion", nil, &size, nil, 0) == 0, size > 0 {
            var buffer = [CChar](repeating: 0, count: size)
            if sysctlbyname("kern.osversion", &buffer, &size, nil, 0) == 0 {
                build = String(cString: buffer)
            }
        }
        if !build.isEmpty {
            return format(LocalizedEntry(
                zhHans: "版本\(version)（版号\(build)）",
                en: "Version \(version) (Build \(build))",
                de: "Version \(version) (Build \(build))",
                es: "Versión \(version) (Compilación \(build))"
            ), locale: locale)
        }
        return format(LocalizedEntry(
            zhHans: "版本 \(version)",
            en: "Version \(version)",
            de: "Version \(version)",
            es: "Versión \(version)"
        ), locale: locale)
    }
}
