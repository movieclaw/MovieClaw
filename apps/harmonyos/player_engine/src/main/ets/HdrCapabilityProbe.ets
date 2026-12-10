import { display } from '@kit.ArkUI';
import { hdrCapability } from '@kit.ArkGraphics2D';

/**
 * 屏幕视频 HDR 能力探测。只回答「这块屏能不能直出 HDR 视频」——
 * 杜比视界解码能力不从这里推：HDR Vivid 屏不等于有杜比视界解码器，
 * 误申报会让服务端把杜比视界原样直通，画面直接错色。
 */
export class HdrCapabilityProbe {
  private static _hdrFormats: hdrCapability.HDRFormat[] | null = null;
  private static _hdrPassthrough: boolean | null = null;

  static probe(): void {
    let formats: hdrCapability.HDRFormat[] = [];
    try {
      const disp = display.getDefaultDisplaySync();
      formats = disp.hdrFormats ?? [];
    } catch (error) {
      formats = [];
    }
    HdrCapabilityProbe._hdrFormats = formats;
    // 只有视频 HDR 格式算直通：NONE(0) 与 IMAGE_HDR_*(4..7) 是照片口径，
    // 屏幕只报它们时 HDR 视频仍必须 tone-map，不能申报 hdr_passthrough。
    let passthrough = false;
    for (const fmt of formats) {
      if (fmt === hdrCapability.HDRFormat.VIDEO_HLG
        || fmt === hdrCapability.HDRFormat.VIDEO_HDR10
        || fmt === hdrCapability.HDRFormat.VIDEO_HDR_VIVID) {
        passthrough = true;
        break;
      }
    }
    HdrCapabilityProbe._hdrPassthrough = passthrough;
  }

  static get hdrPassthrough(): boolean {
    if (HdrCapabilityProbe._hdrPassthrough === null) { HdrCapabilityProbe.probe(); }
    return HdrCapabilityProbe._hdrPassthrough ?? false;
  }

  static get hdrFormats(): hdrCapability.HDRFormat[] {
    if (HdrCapabilityProbe._hdrFormats === null) { HdrCapabilityProbe.probe(); }
    return HdrCapabilityProbe._hdrFormats ?? [];
  }

  static get supportsHdr10(): boolean {
    return HdrCapabilityProbe.hdrFormats.indexOf(hdrCapability.HDRFormat.VIDEO_HDR10) >= 0;
  }

  static get supportsHlg(): boolean {
    return HdrCapabilityProbe.hdrFormats.indexOf(hdrCapability.HDRFormat.VIDEO_HLG) >= 0;
  }

  static get supportsHdrVivid(): boolean {
    return HdrCapabilityProbe.hdrFormats.indexOf(hdrCapability.HDRFormat.VIDEO_HDR_VIVID) >= 0;
  }
}
