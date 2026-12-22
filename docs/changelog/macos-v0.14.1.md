## Mac 0.14.1: Movable player controls, four-language interface, and steadier menus

Drag the floating player control bar wherever it fits your window and keep its position, use MovieClaw for Mac in German and Spanish, and open quality or playback-speed submenus without them resetting during playback.

> ✅ Works with MovieClaw Server 0.31.0 or later, the same as 0.14.0. Download from https://movieclaw.io/en/download and replace the old app. The direct-download edition updates itself.

### Highlights

#### Move the floating player control bar out of the way

When the control bar covers subtitles or sits awkwardly in a corner window, drag it anywhere inside the player frame. MovieClaw remembers its relative position across window resizing, episode-sidebar toggles, full-screen switches, and future sessions.

- Snaps gently to the horizontal center and returns to the default layout when dragged back to the bottom center.
- Choose **Window → Reset Control Bar Position** anytime to restore the default placement.

#### Use MovieClaw for Mac in German and Spanish

Alongside Simplified Chinese and English, the Mac app now supports German (`Deutsch`) and Spanish (`Español`), following your macOS language settings with localized dates, ratings, and formatting.

### More features and improvements

- **Faster embedded subtitle fonts and smoother decoding**: Embedded MKV fonts load right after the first frame, and software-fallback H.264/HEVC playback now uses hardware decoding acceleration where available.

### Fixed

- Opening the quality or playback-speed submenus from the player's **⋯** button while a video was playing could reset or close the menu as playback time ticked forward; both submenus now stay steady while playing.

Thanks to @deejay3rw1n. Full changes: [macos-v0.14.0 → macos-v0.14.1](https://github.com/movieclaw/MovieClaw/compare/macos-v0.14.0...macos-v0.14.1).

---

## 简体中文

## Mac 0.14.1：浮动控制条可自由拖动、四语界面与稳定菜单

播放器浮动控制条现在可以拖到窗口里的任意顺手位置并自动记忆，Mac 版新增德语与西班牙语界面，并修复了播放时展开画质或倍速二级菜单容易被刷掉的问题。

> ✅ 搭配 MovieClaw 服务器 0.31.0 或更新版本即可使用，与 0.14.0 相同。从 https://movieclaw.io/zh/download 下载并替换旧版 App。官网直装版会自己更新。

### 本版亮点

#### 把播放器浮动控制条拖到不挡画面的位置

控制条遮住字幕或放在小窗里不顺手时，直接按住它拖到播放画面内的任意位置即可。调整窗口大小、开关选集侧栏、切换全屏或重新打开播放器后，控制条都会按相对位置还原。

- 拖到画面水平中线附近会自动轻吸附居中，拖回底部居中即可恢复默认位置。
- 也可以随时从菜单栏「窗口 → 恢复控制条默认位置」一键复位。

#### 新增德语与西班牙语界面

除简体中文和英文外，Mac 版现已支持德语（`Deutsch`）与西班牙语（`Español`），跟随 macOS 系统语言切换界面文案与评分、时长等本地化格式。

### 其他新功能与改进

- **内封字幕字体加载更快、解码更顺畅**：MKV 内封字体在出画首帧后即刻加载，软件播放路径的 H.264/HEVC 视频也会优先使用硬件解码加速。

### 修好了

- 播放过程中点控制条上的 **⋯** 展开画质或倍速二级菜单时，此前会随播放进度刷新而反复重置或收起；现在二级菜单在播放期间保持稳定。

感谢 @deejay3rw1n 的贡献。完整改动：[macos-v0.14.0 → macos-v0.14.1](https://github.com/movieclaw/MovieClaw/compare/macos-v0.14.0...macos-v0.14.1)。
