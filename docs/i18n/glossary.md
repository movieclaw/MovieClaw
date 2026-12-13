# 国际化术语表

中文（`zh-Hans`）是唯一事实源。标准支持四种界面语言：**简体中文（`zh-Hans`）**、**英语（`en`）**、**德语（`de`）**、**西班牙语（`es`）**。
英文与西文使用 sentence case；德文遵循德语名词大写与现代非正式敬称（`du`）；西文使用中性现代用语（`tú`）。按钮优先用动词。专有名称保留产品的原有拼写。
同一用途跨端使用同一个语义键；不要因为中文字面相同而合并不同用途的键。

| 中文 (`zh-Hans`) | 英文 (`en`) | 德语 (`de`) | 西班牙语 (`es`) | 说明 |
|---|---|---|---|---|
| 媒体库 | library | Mediathek | biblioteca | 用户创建的媒体库 |
| 影片 | movie | Film | película | 电影实体 |
| 剧集 | TV show / series | Serie | serie | 整部剧 |
| 季 | season | Staffel | temporada | |
| 集 | episode | Folge | episodio | |
| 媒体条目 | media item | Medieneintrag | elemento multimedia | 需要覆盖电影、剧集与其它类型时 |
| 片源 | release / source | Release / Quelle | versión / fuente | 下载候选版本或媒体来源 |
| 原盘 | Blu-ray disc / BDMV | Blu-ray-Disc / BDMV | disco Blu-ray / BDMV | 根据实体光盘或目录结构区分 |
| 刮削 | fetch metadata | Metadaten abrufen | obtener metadatos | 动作；名词用 metadata fetching / Metadatenabruf / obtención de metadatos |
| 元数据 | metadata | Metadaten | metadatos | |
| 整理 | organize | organisieren | organizar | 文件整理动作 |
| 入库 | add to library / import | zur Mediathek hinzufügen / Import | añadir a la biblioteca / importar | |
| 洗版 | upgrade / quality upgrade | Upgrade / Qualitäts-Upgrade | mejora de calidad / mejorar versión | 用更好的版本替换已有片源 |
| 刷流 | ratio boost / ratio boosting | Ratio-Boosting | impulso de ratio | |
| 追新 | follow new episodes | neue Folgen verfolgen | seguir nuevos episodios | |
| 订阅 | subscription | Abo | suscripción | 媒体订阅 |
| 智能订阅 | smart subscription | intelligentes Abo | suscripción inteligente | |
| 下载器 | downloader | Downloader | descargador | 下载服务连接 |
| 转码器 | transcoder | Transcoder | transcodificador | |
| 转码 | transcode | transkodieren | transcodificar | 动作 |
| 直接播放 | direct play | Direktwiedergabe | reproducción directa | |
| 直接串流 | direct stream | Direkt-Stream | transmisión directa | |
| 字幕 | subtitles | Untertitel | subtítulos | |
| 音轨 | audio track | Audiospur | pista de audio | |
| 播放列表 | playlist | Wiedergabeliste | lista de reproducción | |
| 继续观看 | continue watching | Weiterschauen | seguir viendo | |
| 收藏 | favorites | Favoriten | favoritos | 名词；动作使用 Add to favorites / Zu Favoriten hinzufügen / Añadir a favoritos |
| 站点 | tracker / site | Tracker / Seite | tracker / sitio | PT 站点语境用 tracker；普通网站用 site / Seite / sitio |
| 种子 | torrent | Torrent | torrent | |
| 做种 | seeding | Seeden | sembrando / compartiendo | |
| 保种 | keep seeding | weiter seeden | seguir sembrando | |
| 分享率 | ratio | Ratio | ratio | |
| 网盘 | cloud drive | Cloud-Speicher | almacenamiento en la nube | |
| 插件 | plugin | Plugin | plugin | |
| 主题 | theme | Theme | tema | |
| 账号 | account | Konto | cuenta | |
| 用户名 | username | Benutzername | nombre de usuario | |
| 密码 | password | Passwort | contraseña | |
| 成员 | member | Mitglied | miembro | |
| 超级管理员 | super administrator | Super-Administrator | superadministrador | |
| 管理员 | administrator | Administrator | administrador | |
| 登录 | sign in | Anmelden | iniciar sesión | 动词；英文避免 login 作动词 |
| 退出登录 | sign out | Abmelden | cerrar sesión | |
| 初始化 | set up | Einrichtung / einrichten | configurar / configuración inicial | 首次安装动作 |
| 设备 | device | Gerät | dispositivo | |
| 通知 | notification | Benachrichtigung | notificación | |
| 外观与语言 | appearance and language | Darstellung und Sprache | apariencia e idioma | 分区 id 保持 appearance |
| 跟随浏览器 | follow browser | Wie Browser | seguir al navegador | Web 界面语言偏好 |
| 跟随系统 | follow system | Wie System | seguir al sistema | 原生端与桌面端 |
| 工作台 | dashboard | Dashboard | panel | |

不译：MovieClaw、TMDB、IMDb、Douban、qBittorrent、Transmission、Jellyfin、BDMV、HDR、Dolby Vision。
语言选项始终使用自称：`简体中文`、`English`、`Deutsch`、`Español`，不使用国旗。

「关闭」作关闭窗口的动作时使用 Close / Schließen / Cerrar；字幕菜单或功能开关中的关闭状态使用 Off / Aus / Desactivado（`player.subtitles.off`）；关闭某项功能的操作确认按钮使用 Turn off / Ausschalten / Desactivar。

`common.*` 白名单：
- 保存 Save / Speichern / Guardar
- 取消 Cancel / Abbrechen / Cancelar
- 删除 Delete / Löschen / Eliminar
- 确定 Confirm / Bestätigen / Confirmar
- 重试 Retry / Erneut versuchen / Reintentar
- 关闭 Close / Schließen / Cerrar
- 编辑 Edit / Bearbeiten / Editar
- 完成 Done / Fertig / Listo
- 加载中 Loading… / Wird geladen … / Cargando…
- 暂无内容 No content / Kein Inhalt / Sin contenido
- 添加 Add / Hinzufügen / Añadir
- 返回 Back / Zurück / Volver
- 下一步 Next / Weiter / Siguiente
- 上一步 Previous / Zurück / Anterior
- 搜索 Search / Suchen / Buscar
- 清空 Clear / Leeren / Borrar
- 刷新 Refresh / Aktualisieren / Actualizar
- 启用 Enable / Aktivieren / Activar
- 停用 Disable / Deaktivieren / Desactivar
- 复制 Copy / Kopieren / Copiar
- 已复制 Copied / Kopiert / Copiado
- 更多 More / Mehr / Más
- 全选 Select all / Alle auswählen / Seleccionar todo
- 全部 All / Alle / Todo
- 无 None / Keine / Ninguno
- 是 Yes / Ja / Sí
- 否 No / Nein / No
- 打开 Open / Öffnen / Abrir
- 下载 Download / Herunterladen / Descargar
- 上传 Upload / Hochladen / Subir
- 移除 Remove / Entfernen / Quitar
- 重置 Reset / Zurücksetzen / Restablecer
- 继续 Continue / Fortfahren / Continuar
- 暂停 Pause / Pause / Pausar
- 停止 Stop / Stoppen / Detener
- 失败 Failed / Fehlgeschlagen / Error
- 成功 Success / Erfolgreich / Éxito
- 未知 Unknown / Unbekannt / Desconocido
- 可选 Optional / Optional / Opcional
- 必填 Required / Erforderlich / Obligatorio
- 全站共用的网络中断、网络超时、网络重试提示
- 全站时间展示共用：从未 Never / Nie / Nunca、今天早些时候 Earlier today / Heute, früher / Hoy más temprano、昨天 Yesterday / Gestern / Ayer

短语只有在中外文含义都不受语境影响时才能加入白名单。扩充前先更新本表。
