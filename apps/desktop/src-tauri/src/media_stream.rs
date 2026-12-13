//! Loopback streaming capabilities bind media to one origin/account/generation.
//! Credential headers and upstream signed URLs never appear in the local URL.
use crate::{api_proxy, connect, credential_vault, native_auth};
use reqwest::{header, Client, Method};
use serde::Serialize;
use std::{
    collections::HashMap,
    sync::{Arc, LazyLock, Mutex, OnceLock},
    time::{Duration, Instant},
};
use tokio::{
    io::{AsyncReadExt, AsyncWriteExt},
    net::{TcpListener, TcpStream},
    sync::Semaphore,
};
use tokio_util::sync::CancellationToken;
use url::Url;

static LEASES: LazyLock<Mutex<HashMap<String, Lease>>> =
    LazyLock::new(|| Mutex::new(HashMap::new()));
static PORT: OnceLock<u16> = OnceLock::new();
static START: Mutex<()> = Mutex::new(());
static CONNECTIONS: LazyLock<Arc<Semaphore>> = LazyLock::new(|| Arc::new(Semaphore::new(8)));
static CLIENT: LazyLock<Client> = LazyLock::new(|| {
    Client::builder()
        .user_agent(concat!(
            "MovieClaw-Windows/",
            env!("CARGO_PKG_VERSION"),
            " (Windows)"
        ))
        .connect_timeout(Duration::from_secs(5))
        .read_timeout(Duration::from_secs(30))
        .redirect(reqwest::redirect::Policy::none())
        .build()
        .expect("media HTTP client")
});

#[derive(Clone)]
struct Lease {
    target: Url,
    base: Url,
    identity: Option<native_auth::Identity>,
    cookies: api_proxy::CookieSnapshot,
    generation: u64,
    expires: Instant,
    cancellation: CancellationToken,
    resources: Arc<Mutex<PlaylistResources>>,
}
#[derive(Default)]
struct PlaylistResources {
    indices: HashMap<String, usize>,
    targets: Vec<Url>,
}
#[derive(Serialize)]
#[serde(rename_all = "camelCase")]
pub struct StreamGrant {
    pub stream_id: String,
    pub url: String,
}

fn start() -> Result<u16, String> {
    let _guard = START.lock().unwrap();
    if let Some(port) = PORT.get() {
        return Ok(*port);
    }
    let listener = std::net::TcpListener::bind((std::net::Ipv4Addr::LOCALHOST, 0))
        .map_err(|_| crate::i18n::tr("stream.start_failed").to_owned())?;
    listener
        .set_nonblocking(true)
        .map_err(|_| crate::i18n::tr("stream.configure_failed").to_owned())?;
    let port = listener
        .local_addr()
        .map_err(|_| crate::i18n::tr("stream.port_failed").to_owned())?
        .port();
    tauri::async_runtime::spawn(async move {
        let Ok(listener) = TcpListener::from_std(listener) else {
            return;
        };
        while let Ok((socket, address)) = listener.accept().await {
            if !address.ip().is_loopback() {
                continue;
            }
            let permit = CONNECTIONS.clone().try_acquire_owned();
            tauri::async_runtime::spawn(async move {
                if let Ok(_permit) = permit {
                    let _ = serve(socket).await;
                } else {
                    let mut socket = socket;
                    let _ = reply(&mut socket, 503, "Media stream concurrency limit").await;
                }
            });
        }
    });
    let _ = PORT.set(port);
    Ok(port)
}

pub fn grant_native(value: &str) -> Result<StreamGrant, String> {
    let context = native_auth::load_context()?;
    let captured_generation = context.generation;
    let server = &context.server;
    if server.is_empty() {
        return Err(crate::i18n::tr("stream.server_unconfigured").into());
    }
    let base = connect::validate_http_url(&server)?;
    let mut target = if value.starts_with("http://") || value.starts_with("https://") {
        connect::validate_http_url(value)?
    } else {
        connect::validate_http_url(&format!(
            "{}/{}",
            server.trim_end_matches('/'),
            value.trim_start_matches('/')
        ))?
    };
    let username = target
        .query_pairs()
        .find(|(name, _)| name == "mc_account")
        .map(|(_, value)| value.into_owned());
    if username.is_some() {
        let remaining: Vec<_> = target
            .query_pairs()
            .filter(|(name, _)| name != "mc_account")
            .map(|(name, value)| (name.into_owned(), value.into_owned()))
            .collect();
        target.set_query(None);
        target.query_pairs_mut().extend_pairs(remaining);
    }
    let in_scope = connect::url_in_server_scope(&base, &target);
    let identity = if in_scope {
        native_auth::identity(&server, username.as_deref())?
    } else {
        None
    };
    let cookies = if in_scope && identity.is_none() {
        api_proxy::cookie_snapshot(&base)
    } else {
        api_proxy::CookieSnapshot::default()
    };
    if captured_generation != native_auth::generation() {
        return Err(crate::i18n::tr("proxy.context_changed").into());
    }
    let id = format!(
        "{}{}",
        credential_vault::random_id()?,
        credential_vault::random_id()?
    );
    let port = start()?;
    native_auth::with_current(&context, || {
        let mut leases = LEASES.lock().unwrap();
        remove_expired_leases(&mut leases, Instant::now());
        if leases.len() >= 128 {
            return Err(crate::i18n::tr("stream.too_many_leases").into());
        }
        leases.insert(
            id.clone(),
            Lease {
                target,
                base: base.clone(),
                identity,
                cookies: if native_auth::cookie_credentials_allowed(&base) {
                    cookies
                } else {
                    api_proxy::CookieSnapshot::default()
                },
                generation: captured_generation,
                expires: Instant::now() + Duration::from_secs(4 * 3600),
                cancellation: CancellationToken::new(),
                resources: Arc::new(Mutex::new(PlaylistResources::default())),
            },
        );
        Ok(StreamGrant {
            url: format!("http://127.0.0.1:{port}/media/{id}"),
            stream_id: id,
        })
    })
}
#[tauri::command]
pub fn grant_media_stream(url: String) -> Result<StreamGrant, String> {
    grant_native(&url)
}
#[tauri::command]
pub fn release_media_stream(stream_id: String) -> bool {
    release(&stream_id)
}
pub fn release(id: &str) -> bool {
    if let Some(lease) = LEASES.lock().unwrap().remove(id) {
        lease.cancellation.cancel();
        true
    } else {
        false
    }
}
fn remove_expired_leases(leases: &mut HashMap<String, Lease>, now: Instant) {
    leases.retain(|_, lease| {
        if lease.expires <= now || lease.cancellation.is_cancelled() {
            // A transfer owns a clone of this token. Cancel before removing the
            // registry entry, otherwise that transfer would lose its revoker.
            lease.cancellation.cancel();
            false
        } else {
            true
        }
    });
}
fn renew_at(lease: &mut Lease, now: Instant) -> bool {
    if lease.generation != native_auth::generation()
        || lease.cancellation.is_cancelled()
        || lease.expires <= now
    {
        return false;
    }
    lease.expires = now + Duration::from_secs(4 * 3600);
    true
}
pub fn renew(id: &str) -> bool {
    LEASES
        .lock()
        .unwrap()
        .get_mut(id)
        .is_some_and(|lease| renew_at(lease, Instant::now()))
}
#[tauri::command]
pub fn renew_media_stream(stream_id: String) -> bool {
    renew(&stream_id)
}
pub(crate) fn revoke_before(epoch: u64) {
    LEASES.lock().unwrap().retain(|_, lease| {
        if lease.generation < epoch {
            lease.cancellation.cancel();
            false
        } else {
            true
        }
    });
}
pub fn revoke_all() {
    for (_, lease) in LEASES.lock().unwrap().drain() {
        lease.cancellation.cancel();
    }
}

fn trusted_origin(origin: &str) -> bool {
    matches!(
        origin,
        "http://tauri.localhost"
            | "https://tauri.localhost"
            | "tauri://localhost"
            | "http://localhost:1420"
    )
}
async fn reply(socket: &mut TcpStream, status: u16, message: &str) -> Result<(), String> {
    socket.write_all(format!("HTTP/1.1 {status} Error\r\nContent-Length: {}\r\nConnection: close\r\nCache-Control: no-store\r\n\r\n{message}",message.len()).as_bytes()).await.map_err(|_|"local socket closed".into())
}
async fn serve(mut socket: TcpStream) -> Result<(), String> {
    let mut input = Vec::new();
    let mut buffer = [0; 1024];
    loop {
        let count = tokio::time::timeout(Duration::from_secs(5), socket.read(&mut buffer))
            .await
            .map_err(|_| "request header timeout")?
            .map_err(|_| "local socket closed")?;
        if count == 0 {
            return Ok(());
        }
        input.extend_from_slice(&buffer[..count]);
        if input.len() > 16 * 1024 {
            return reply(&mut socket, 431, "Request header too large").await;
        }
        if input.windows(4).any(|v| v == b"\r\n\r\n") {
            break;
        }
    }
    let text = std::str::from_utf8(&input).map_err(|_| "invalid request")?;
    let mut lines = text.split("\r\n");
    let mut first = lines.next().unwrap_or_default().split_whitespace();
    let method = first.next().unwrap_or_default();
    let path = first.next().unwrap_or_default();
    if !matches!(method, "GET" | "HEAD" | "OPTIONS") {
        return reply(&mut socket, 405, "Method not allowed").await;
    }
    let mut headers = HashMap::new();
    for line in lines {
        if let Some((name, value)) = line.split_once(':') {
            headers.insert(name.trim().to_ascii_lowercase(), value.trim().to_owned());
        }
    }
    let origin = headers.get("origin");
    if origin.is_some_and(|value| !trusted_origin(value)) {
        return reply(&mut socket, 403, "Origin not allowed").await;
    }
    let Some((id, resource)) = media_path(path) else {
        return reply(&mut socket, 404, "Unknown media capability").await;
    };
    let lease = {
        let mut leases = LEASES.lock().unwrap();
        leases.get_mut(id).and_then(|lease| {
            if renew_at(lease, Instant::now()) {
                Some(lease.clone())
            } else {
                None
            }
        })
    };
    let Some(mut lease) = lease.filter(|v| {
        v.generation == native_auth::generation()
            && v.expires > Instant::now()
            && !v.cancellation.is_cancelled()
    }) else {
        return reply(&mut socket, 410, "Media capability expired").await;
    };
    if let Some(index) = resource {
        let target = lease.resources.lock().unwrap().targets.get(index).cloned();
        let Some(target) = target else {
            return reply(&mut socket, 404, "Unknown playlist resource").await;
        };
        lease.target = target;
    }
    if method == "OPTIONS" {
        let origin = origin
            .map(String::as_str)
            .unwrap_or("http://tauri.localhost");
        return socket.write_all(format!("HTTP/1.1 204 No Content\r\nAccess-Control-Allow-Origin: {origin}\r\nAccess-Control-Allow-Methods: GET, HEAD, OPTIONS\r\nAccess-Control-Allow-Headers: Range, If-Range, If-None-Match, If-Modified-Since, Accept\r\nAccess-Control-Max-Age: 60\r\nContent-Length: 0\r\nConnection: close\r\n\r\n").as_bytes()).await.map_err(|_|"local socket closed".into());
    }
    let transfer = async {
        let response = upstream(&lease, method, &headers).await?;
        if method == "GET" && response.status().is_success() && is_playlist(&response) {
            return pipe_playlist(
                &mut socket,
                response,
                &lease,
                id,
                origin.map(String::as_str),
            )
            .await;
        }
        pipe_response(
            &mut socket,
            response,
            origin.map(String::as_str),
            method == "HEAD",
        )
        .await
    };
    tokio::select! {biased;_ = lease.cancellation.cancelled()=>Ok(()),result=transfer=>result}
}
fn media_path(path: &str) -> Option<(&str, Option<usize>)> {
    let rest = path.strip_prefix("/media/")?;
    let (id, suffix) = rest
        .split_once('/')
        .map_or((rest, None), |(id, suffix)| (id, Some(suffix)));
    if id.is_empty() || !id.bytes().all(|c| c.is_ascii_alphanumeric() || c == b'-') {
        return None;
    }
    let resource = match suffix {
        None => None,
        Some(suffix) => Some(suffix.strip_prefix("resource/")?.parse::<usize>().ok()?),
    };
    Some((id, resource))
}
fn is_playlist(response: &reqwest::Response) -> bool {
    response
        .url()
        .path()
        .to_ascii_lowercase()
        .ends_with(".m3u8")
        || response
            .headers()
            .get(header::CONTENT_TYPE)
            .and_then(|value| value.to_str().ok())
            .is_some_and(|value| {
                matches!(
                    value
                        .split(';')
                        .next()
                        .unwrap_or("")
                        .trim()
                        .to_ascii_lowercase()
                        .as_str(),
                    "application/vnd.apple.mpegurl"
                        | "application/x-mpegurl"
                        | "audio/mpegurl"
                        | "audio/x-mpegurl"
                )
            })
}
fn playlist_resource(
    lease: &Lease,
    playlist: &Url,
    id: &str,
    value: &str,
) -> Result<String, String> {
    let target = playlist
        .join(value)
        .map_err(|_| "invalid playlist resource")?;
    connect::validate_http_url(target.as_str())?;
    if playlist.scheme() == "https" && target.scheme() != "https" {
        return Err("playlist HTTPS downgrade refused".into());
    }
    let mut resources = lease.resources.lock().unwrap();
    let index = if let Some(index) = resources.indices.get(target.as_str()) {
        *index
    } else {
        if resources.targets.len() >= 65536 {
            return Err("playlist resource limit".into());
        }
        let index = resources.targets.len();
        resources.indices.insert(target.to_string(), index);
        resources.targets.push(target);
        index
    };
    Ok(format!("/media/{id}/resource/{index}"))
}
fn rewrite_playlist(lease: &Lease, playlist: &Url, id: &str, body: &str) -> Result<String, String> {
    if !body.trim_start_matches('\u{feff}').starts_with("#EXTM3U") {
        return Err("invalid HLS playlist".into());
    }
    let mut output = String::with_capacity(body.len());
    for line in body.lines() {
        if !line.starts_with('#') && !line.trim().is_empty() {
            output.push_str(&playlist_resource(lease, playlist, id, line.trim())?);
        } else {
            let mut rest = line;
            // URI attributes cover initialization, keys, rendition and iframe playlists.
            while let Some(offset) = rest.find("URI=\"") {
                let start = offset + 5;
                output.push_str(&rest[..start]);
                let end = rest[start..].find('"').ok_or("invalid playlist URI")? + start;
                output.push_str(&playlist_resource(lease, playlist, id, &rest[start..end])?);
                rest = &rest[end..];
            }
            output.push_str(rest);
        }
        output.push('\n');
    }
    Ok(output)
}
async fn pipe_playlist(
    socket: &mut TcpStream,
    mut response: reqwest::Response,
    lease: &Lease,
    id: &str,
    origin: Option<&str>,
) -> Result<(), String> {
    let playlist = response.url().clone();
    let mut body = Vec::new();
    while let Some(chunk) = response
        .chunk()
        .await
        .map_err(|_| "playlist response interrupted")?
    {
        if body.len() + chunk.len() > 16 * 1024 * 1024 {
            return Err("playlist too large".into());
        }
        body.extend_from_slice(&chunk);
    }
    let body = std::str::from_utf8(&body).map_err(|_| "invalid playlist encoding")?;
    let output = rewrite_playlist(lease, &playlist, id, body)?;
    let cors = origin
        .map(|origin| format!("Access-Control-Allow-Origin: {origin}\r\nVary: Origin\r\n"))
        .unwrap_or_default();
    let headers = format!("HTTP/1.1 200 Media\r\nContent-Type: application/vnd.apple.mpegurl\r\nContent-Length: {}\r\nConnection: close\r\nCache-Control: no-store\r\n{cors}\r\n", output.len());
    socket
        .write_all(headers.as_bytes())
        .await
        .map_err(|_| "local socket closed")?;
    socket
        .write_all(output.as_bytes())
        .await
        .map_err(|_| "local socket closed".into())
}
async fn upstream(
    lease: &Lease,
    method: &str,
    headers: &HashMap<String, String>,
) -> Result<reqwest::Response, String> {
    let mut url = lease.target.clone();
    for hop in 0..=5 {
        let mut request = CLIENT.request(
            if method == "HEAD" {
                Method::HEAD
            } else {
                Method::GET
            },
            url.clone(),
        );
        for name in [
            "range",
            "if-range",
            "if-none-match",
            "if-modified-since",
            "accept",
        ] {
            if let Some(value) = headers.get(name) {
                request = request.header(name, value);
            }
        }
        if connect::url_in_server_scope(&lease.base, &url) {
            if let Some(identity) = &lease.identity {
                request = request.bearer_auth(&identity.token);
            } else if let Some(cookie) = lease.cookies.header(&url) {
                request = request.header(header::COOKIE, cookie);
            }
        }
        let response = tokio::time::timeout(Duration::from_secs(30), request.send())
            .await
            .map_err(|_| "media response timeout")?
            .map_err(|_| "media upstream failed")?;
        if response.status().as_u16() == 401 && connect::url_in_server_scope(&lease.base, &url) {
            if let Some(identity) = &lease.identity {
                native_auth::invalidate(identity);
            }
        }
        if matches!(response.status().as_u16(), 301 | 302 | 303 | 307 | 308) {
            if hop == 5 {
                return Err("media redirect limit".into());
            }
            let location = response
                .headers()
                .get(header::LOCATION)
                .and_then(|v| v.to_str().ok())
                .ok_or("invalid media redirect")?;
            let next = url.join(location).map_err(|_| "invalid media redirect")?;
            connect::validate_http_url(next.as_str())?;
            if url.scheme() == "https" && next.scheme() != "https" {
                return Err("media HTTPS downgrade refused".into());
            }
            url = next;
            continue;
        }
        return Ok(response);
    }
    Err("media redirect limit".into())
}
async fn pipe_response(
    socket: &mut TcpStream,
    mut response: reqwest::Response,
    origin: Option<&str>,
    head: bool,
) -> Result<(), String> {
    let status = response.status().as_u16();
    let content_length = response
        .headers()
        .get(header::CONTENT_LENGTH)
        .and_then(|v| v.to_str().ok())
        .and_then(|v| v.parse::<u64>().ok());
    let mut output =
        format!("HTTP/1.1 {status} Media\r\nConnection: close\r\nCache-Control: no-store\r\n");
    for name in [
        "content-type",
        "content-range",
        "accept-ranges",
        "etag",
        "last-modified",
        "server-timing",
    ] {
        if let Some(value) = response.headers().get(name).and_then(|v| v.to_str().ok()) {
            output.push_str(&format!("{name}: {value}\r\n"));
        }
    }
    if let Some(length) = content_length {
        output.push_str(&format!("Content-Length: {length}\r\n"));
    } else if !head {
        output.push_str("Transfer-Encoding: chunked\r\n");
    }
    if let Some(origin) = origin {
        output.push_str(&format!("Access-Control-Allow-Origin: {origin}\r\nAccess-Control-Expose-Headers: Content-Length, Content-Range, Accept-Ranges, ETag, Server-Timing\r\nVary: Origin\r\n"));
    }
    output.push_str("\r\n");
    socket
        .write_all(output.as_bytes())
        .await
        .map_err(|_| "local socket closed")?;
    if head {
        return Ok(());
    }
    while let Some(chunk) = response
        .chunk()
        .await
        .map_err(|_| "media response interrupted")?
    {
        let write = async {
            if content_length.is_none() {
                socket
                    .write_all(format!("{:x}\r\n", chunk.len()).as_bytes())
                    .await?;
            }
            socket.write_all(&chunk).await?;
            if content_length.is_none() {
                socket.write_all(b"\r\n").await?;
            }
            Ok::<_, std::io::Error>(())
        };
        tokio::time::timeout(Duration::from_secs(15), write)
            .await
            .map_err(|_| "media consumer stalled")?
            .map_err(|_| "local socket closed")?;
    }
    if content_length.is_none() {
        socket
            .write_all(b"0\r\n\r\n")
            .await
            .map_err(|_| "local socket closed")?;
    }
    Ok(())
}

#[cfg(test)]
mod tests {
    use super::*;
    fn playlist_lease(target: &str) -> Lease {
        let target = Url::parse(target).unwrap();
        Lease {
            base: Url::parse(&target.origin().ascii_serialization()).unwrap(),
            target,
            identity: None,
            cookies: api_proxy::CookieSnapshot::default(),
            generation: generation(),
            expires: Instant::now() + Duration::from_secs(60),
            cancellation: CancellationToken::new(),
            resources: Arc::new(Mutex::new(PlaylistResources::default())),
        }
    }
    #[test]
    fn hls_resource_urls_are_opaque_bounded_and_reject_unsafe_schemes() {
        let lease = playlist_lease("https://nas.test/api/session/master.m3u8");
        let manifest = "#EXTM3U\n#EXT-X-MEDIA:TYPE=AUDIO,URI=\"audio/list.m3u8?token=secret\"\n#EXT-X-MAP:URI=\"init.mp4?token=secret\",BYTERANGE=\"20@0\"\n#EXT-X-KEY:METHOD=AES-128,URI=\"https://cdn.test/key?token=secret\"\nsegment.m4s?token=secret\nsegment.m4s?token=secret\n";
        let rewritten = rewrite_playlist(&lease, &lease.target, "opaque", manifest).unwrap();
        assert!(
            !rewritten.contains("secret")
                && !rewritten.contains("nas.test")
                && !rewritten.contains("cdn.test")
        );
        assert!(rewritten.contains("URI=\"/media/opaque/resource/1\",BYTERANGE=\"20@0\""));
        let resources = lease.resources.lock().unwrap();
        assert_eq!(resources.targets.len(), 4);
        assert_eq!(
            resources.targets[0].as_str(),
            "https://nas.test/api/session/audio/list.m3u8?token=secret"
        );
        assert_eq!(
            resources.targets[3].as_str(),
            "https://nas.test/api/session/segment.m4s?token=secret"
        );
        drop(resources);
        for value in [
            "file:///C:/private",
            "data:text/plain,secret",
            "http://nas.test/unencrypted",
            "https://user:password@nas.test/key",
        ] {
            assert!(playlist_resource(&lease, &lease.target, "opaque", value).is_err());
        }
        assert!(rewrite_playlist(&lease, &lease.target, "opaque", "not HLS").is_err());
        for path in [
            "/media/id/resource/../1",
            "/media/id/resource/1?url=https://evil.test",
            "/media/id/arbitrary",
            "/media/id/resource/-1",
        ] {
            assert!(media_path(path).is_none());
        }
    }
    #[test]
    fn native_hls_fetches_nested_playlist_init_key_and_range_then_revokes_all_resources() {
        native_auth::with_context_read(|| {
            use std::io::{Read, Write};
            let upstream_listener = std::net::TcpListener::bind("127.0.0.1:0").unwrap();
            let address = upstream_listener.local_addr().unwrap();
            let handler = std::thread::spawn(move || {
                for _ in 0..5 {
                    let (mut socket, _) = upstream_listener.accept().unwrap();
                    let mut buffer = [0; 8192];
                    let count = socket.read(&mut buffer).unwrap();
                    let request = String::from_utf8_lossy(&buffer[..count]);
                    assert!(request.contains("session=private-cookie"));
                    let path = request.split_whitespace().nth(1).unwrap();
                    let (status, content_type, extra, body) = match path {
                        "/session/master.m3u8" => (200, "application/vnd.apple.mpegurl", "", "#EXTM3U\n#EXT-X-STREAM-INF:BANDWIDTH=1\nvideo/list.m3u8?token=secret\n"),
                        "/session/video/list.m3u8?token=secret" => (200, "application/vnd.apple.mpegurl", "", "#EXTM3U\n#EXT-X-MAP:URI=\"init.mp4?token=secret\"\n#EXT-X-KEY:METHOD=AES-128,URI=\"../key?token=secret\"\n#EXTINF:1,\nsegment.m4s?token=secret\n#EXT-X-ENDLIST\n"),
                        "/session/video/init.mp4?token=secret" => (200, "video/mp4", "", "init"),
                        "/session/key?token=secret" => (200, "application/octet-stream", "", "key"),
                        "/session/video/segment.m4s?token=secret" => {
                            assert!(request.to_ascii_lowercase().contains("range: bytes=2-5"));
                            (206, "video/mp4", "Content-Range: bytes 2-5/8\r\n", "cdef")
                        }
                        _ => panic!("unexpected HLS path"),
                    };
                    write!(socket, "HTTP/1.1 {status} OK\r\nContent-Type: {content_type}\r\nContent-Length: {}\r\n{extra}Connection: close\r\n\r\n{body}", body.len()).unwrap();
                }
            });
            let runtime = tokio::runtime::Builder::new_current_thread()
                .enable_all()
                .build()
                .unwrap();
            runtime.block_on(async {
                let local = TcpListener::bind("127.0.0.1:0").await.unwrap();
                let local_address = local.local_addr().unwrap();
                let mut lease = playlist_lease(&format!("http://{address}/session/master.m3u8"));
                lease.cookies = api_proxy::CookieSnapshot::test_cookie(
                    &lease.base,
                    "session",
                    "private-cookie",
                    "/session",
                );
                let id = "hls-test-resource";
                LEASES.lock().unwrap().insert(id.into(), lease);
                let serving = tokio::spawn(async move {
                    for _ in 0..7 {
                        let (socket, _) = local.accept().await.unwrap();
                        serve(socket).await.unwrap();
                    }
                });
                let client = Client::new();
                let root = format!("http://{local_address}/media/{id}");
                let master = client
                    .get(&root)
                    .send()
                    .await
                    .unwrap()
                    .text()
                    .await
                    .unwrap();
                assert!(!master.contains("secret"));
                let variant = master.lines().find(|line| !line.starts_with('#')).unwrap();
                let media = client
                    .get(format!("http://{local_address}{variant}"))
                    .send()
                    .await
                    .unwrap()
                    .text()
                    .await
                    .unwrap();
                assert!(media.contains(&format!("URI=\"/media/{id}/resource/1\"")));
                for (index, expected) in [(1, "init"), (2, "key"), (3, "cdef")] {
                    let mut request = client.get(format!("{root}/resource/{index}"));
                    if index == 3 {
                        request = request.header("Range", "bytes=2-5");
                    }
                    let response = request.send().await.unwrap();
                    if index == 3 {
                        assert_eq!(response.headers()["content-range"], "bytes 2-5/8");
                    }
                    assert_eq!(response.text().await.unwrap(), expected);
                }
                assert_eq!(
                    client
                        .get(format!("{root}/resource/999"))
                        .send()
                        .await
                        .unwrap()
                        .status(),
                    404
                );
                assert!(release(id));
                assert_eq!(
                    client
                        .get(format!("{root}/resource/1"))
                        .send()
                        .await
                        .unwrap()
                        .status(),
                    410
                );
                serving.await.unwrap();
            });
            handler.join().unwrap();
        });
    }
    #[test]
    fn only_desktop_origins_can_read_media_capabilities() {
        assert!(trusted_origin("http://tauri.localhost"));
        assert!(!trusted_origin("https://attacker.test"));
        assert!(!trusted_origin("null"));
    }
    #[tokio::test]
    async fn streaming_range_preserves_partial_content_without_base64() {
        let listener = std::net::TcpListener::bind("127.0.0.1:0").unwrap();
        let address = listener.local_addr().unwrap();
        let server = std::thread::spawn(move || {
            use std::io::{Read, Write};
            let (mut socket, _) = listener.accept().unwrap();
            let mut buffer = [0; 8192];
            let count = socket.read(&mut buffer).unwrap();
            let request = String::from_utf8_lossy(&buffer[..count]);
            assert!(request.to_ascii_lowercase().contains("range: bytes=2-5"));
            assert!(!request.to_ascii_lowercase().contains("cookie:"));
            socket.write_all(b"HTTP/1.1 206 Partial Content\r\nContent-Length: 4\r\nContent-Range: bytes 2-5/8\r\nContent-Type: video/mp4\r\n\r\ncdef").unwrap();
        });
        let lease = Lease {
            target: Url::parse(&format!("http://{address}/video")).unwrap(),
            base: Url::parse("https://configured.test").unwrap(),
            identity: None,
            cookies: api_proxy::CookieSnapshot::test_cookie(
                &Url::parse("https://configured.test").unwrap(),
                "private",
                "must-not-leak",
                "/",
            ),
            generation: generation(),
            expires: Instant::now() + Duration::from_secs(5),
            cancellation: CancellationToken::new(),
            resources: Arc::new(Mutex::new(PlaylistResources::default())),
        };
        let response = upstream(
            &lease,
            "GET",
            &HashMap::from([("range".into(), "bytes=2-5".into())]),
        )
        .await
        .unwrap();
        assert_eq!(response.status().as_u16(), 206);
        assert_eq!(response.headers()["content-range"], "bytes 2-5/8");
        assert_eq!(response.bytes().await.unwrap(), "cdef");
        server.join().unwrap();
    }
    #[tokio::test]
    async fn redirected_cookie_snapshot_obeys_each_hop_path() {
        use std::io::{Read, Write};
        let listener = std::net::TcpListener::bind("127.0.0.1:0").unwrap();
        let target = Url::parse(&format!(
            "http://{}/media/private/file",
            listener.local_addr().unwrap()
        ))
        .unwrap();
        let captured = api_proxy::CookieSnapshot::test_cookie(
            &target,
            "private",
            "narrow-cookie",
            "/media/private",
        );
        let handler = std::thread::spawn(move || {
            for hop in 0..2 {
                let (mut socket, _) = listener.accept().unwrap();
                let mut bytes = [0; 8192];
                let count = socket.read(&mut bytes).unwrap();
                let text = String::from_utf8_lossy(&bytes[..count]).to_ascii_lowercase();
                if hop == 0 {
                    assert!(text.contains("cookie: private=narrow-cookie"));
                    socket.write_all(b"HTTP/1.1 302 Found\r\nLocation: /api/public\r\nContent-Length: 0\r\nConnection: close\r\n\r\n").unwrap();
                } else {
                    assert!(text.starts_with("get /api/public "));
                    assert!(!text.contains("cookie:"));
                    socket
                        .write_all(
                            b"HTTP/1.1 200 OK\r\nContent-Length: 2\r\nConnection: close\r\n\r\nok",
                        )
                        .unwrap();
                }
            }
        });
        let lease = Lease {
            base: Url::parse(&target.origin().ascii_serialization()).unwrap(),
            target,
            cookies: captured,
            identity: None,
            generation: generation(),
            expires: Instant::now() + Duration::from_secs(5),
            cancellation: CancellationToken::new(),
            resources: Arc::new(Mutex::new(PlaylistResources::default())),
        };
        assert_eq!(
            upstream(&lease, "GET", &HashMap::new())
                .await
                .unwrap()
                .bytes()
                .await
                .unwrap(),
            "ok"
        );
        handler.join().unwrap();
    }
    fn generation() -> u64 {
        native_auth::generation()
    }
    #[tokio::test]
    async fn short_ttl_cleanup_closes_actual_inflight_upstream_stream() {
        use std::io::{Read, Write};
        let listener = std::net::TcpListener::bind("127.0.0.1:0").unwrap();
        let target =
            Url::parse(&format!("http://{}/video", listener.local_addr().unwrap())).unwrap();
        let (started, waiting) = tokio::sync::oneshot::channel();
        let handler = std::thread::spawn(move || {
            let (mut socket, _) = listener.accept().unwrap();
            socket
                .set_read_timeout(Some(Duration::from_secs(3)))
                .unwrap();
            let mut buffer = [0; 4096];
            socket.read(&mut buffer).unwrap();
            socket.write_all(b"HTTP/1.1 200 OK\r\nContent-Length: 1000000\r\nConnection: close\r\n\r\npartial-stream").unwrap();
            started.send(()).unwrap();
            match socket.read(&mut buffer) {
                Ok(0) => true,
                Err(error) => matches!(
                    error.kind(),
                    std::io::ErrorKind::ConnectionReset | std::io::ErrorKind::ConnectionAborted
                ),
                _ => false,
            }
        });
        let lease = Lease {
            base: Url::parse(&target.origin().ascii_serialization()).unwrap(),
            target,
            identity: None,
            cookies: api_proxy::CookieSnapshot::default(),
            generation: generation(),
            expires: Instant::now() + Duration::from_millis(30),
            cancellation: CancellationToken::new(),
            resources: Arc::new(Mutex::new(PlaylistResources::default())),
        };
        let transfer = lease.clone();
        let mut leases = HashMap::from([("short".into(), lease)]);
        let task = tokio::spawn(async move {
            let operation = async {
                upstream(&transfer, "GET", &HashMap::new())
                    .await
                    .unwrap()
                    .bytes()
                    .await
                    .unwrap()
            };
            tokio::select! {biased;_=transfer.cancellation.cancelled()=>true,_=operation=>false}
        });
        waiting.await.unwrap();
        tokio::time::sleep(Duration::from_millis(40)).await;
        remove_expired_leases(&mut leases, Instant::now());
        assert!(leases.is_empty());
        assert!(task.await.unwrap());
        assert!(tokio::task::spawn_blocking(move || handler.join().unwrap())
            .await
            .unwrap());
    }
    #[test]
    fn expired_registry_cleanup_cancels_inflight_transfer_clone() {
        let now = Instant::now();
        let lease = Lease {
            target: Url::parse("https://server/media").unwrap(),
            base: Url::parse("https://server").unwrap(),
            identity: None,
            cookies: api_proxy::CookieSnapshot::default(),
            generation: generation(),
            expires: now - Duration::from_secs(1),
            cancellation: CancellationToken::new(),
            resources: Arc::new(Mutex::new(PlaylistResources::default())),
        };
        let in_flight = lease.clone();
        let mut leases = HashMap::from([("expired".into(), lease)]);
        remove_expired_leases(&mut leases, now);
        assert!(leases.is_empty());
        assert!(in_flight.cancellation.is_cancelled());
    }
    #[test]
    fn active_capability_renews_but_revoked_or_expired_capability_cannot_return() {
        native_auth::with_context_read(|| {
            let now = Instant::now();
            let mut lease = Lease {
                target: Url::parse("https://server/media").unwrap(),
                base: Url::parse("https://server").unwrap(),
                identity: None,
                cookies: api_proxy::CookieSnapshot::default(),
                generation: generation(),
                expires: now + Duration::from_secs(1),
                cancellation: CancellationToken::new(),
                resources: Arc::new(Mutex::new(PlaylistResources::default())),
            };
            assert!(renew_at(&mut lease, now));
            assert!(lease.expires >= now + Duration::from_secs(4 * 3600));
            lease.cancellation.cancel();
            assert!(!renew_at(&mut lease, now));
            lease.cancellation = CancellationToken::new();
            lease.expires = now - Duration::from_secs(1);
            assert!(!renew_at(&mut lease, now));
        });
    }
}
