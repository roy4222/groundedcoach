import { DataTexture, MeshToonMaterial, NearestFilter, RedFormat } from 'three';

/**
 * 卡通明暗的階數：亮面、中間、暗面。數值是該階的受光比例（0–255）。
 * MeshToonMaterial 用這張 1D 貼圖把平滑的受光切成色塊。
 */
export const TOON_LEVELS: readonly number[] = [40, 150, 255];

/** 人偶配色。灰身體、黑四肢、紅頭帶，啞鈴用黃色片子讓它在灰底上跳出來。 */
export const PALETTE = {
  body: 0xa9a9a6,
  limb: 0x2f2f33,
  band: 0xd8352c,
  plate: 0xf1b42f,
  handle: 0x55565c,
} as const;

export type PaletteKey = keyof typeof PALETTE;

export function createToonGradient(levels: readonly number[] = TOON_LEVELS): DataTexture {
  const texture = new DataTexture(Uint8Array.from(levels), levels.length, 1, RedFormat);
  // 不能內插，否則色塊邊界會變成漸層。
  texture.minFilter = NearestFilter;
  texture.magFilter = NearestFilter;
  texture.generateMipmaps = false;
  texture.needsUpdate = true;
  return texture;
}

export type ToonMaterials = Record<PaletteKey, MeshToonMaterial>;

/** 一組共用同一張明暗貼圖的卡通材質，每種顏色一個。 */
export function createToonMaterials(gradientMap = createToonGradient()): ToonMaterials {
  const make = (color: number) => new MeshToonMaterial({ color, gradientMap });
  return {
    body: make(PALETTE.body),
    limb: make(PALETTE.limb),
    band: make(PALETTE.band),
    plate: make(PALETTE.plate),
    handle: make(PALETTE.handle),
  };
}
