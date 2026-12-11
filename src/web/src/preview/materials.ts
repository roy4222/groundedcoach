import { DataTexture, MeshToonMaterial, NearestFilter, RedFormat } from 'three';

/**
 * 卡通明暗的階數，由暗到亮：暗面、中間、亮面。數值是該階的受光比例（0–255）。
 * MeshToonMaterial 用這張 1D 貼圖把平滑的受光切成色塊。
 */
const TOON_LEVELS: readonly number[] = [40, 150, 255];

/** 人偶配色。灰身體、黑四肢、紅頭帶，啞鈴用黃色片子讓它在灰底上跳出來。 */
const PALETTE = {
  body: 0xa9a9a6,
  limb: 0x2f2f33,
  band: 0xd8352c,
  plate: 0xf1b42f,
  handle: 0x55565c,
  /** 常見錯誤版標紅的部位；比頭帶更亮、更純的紅，兩者並排也分得出來。 */
  error: 0xff2a1f,
} as const;

export type PaletteKey = keyof typeof PALETTE;

function createToonGradient(): DataTexture {
  const texture = new DataTexture(Uint8Array.from(TOON_LEVELS), TOON_LEVELS.length, 1, RedFormat);
  // 色塊邊界要硬，不能內插（DataTexture 預設就是這樣，寫明是因為卡通明暗靠它）。
  texture.minFilter = NearestFilter;
  texture.magFilter = NearestFilter;
  texture.generateMipmaps = false;
  texture.needsUpdate = true;
  return texture;
}

export type ToonMaterials = Record<PaletteKey, MeshToonMaterial>;

/** 一組共用同一張明暗貼圖的卡通材質，每種顏色一個。 */
export function createToonMaterials(): ToonMaterials {
  const gradientMap = createToonGradient();
  const make = (color: number) => new MeshToonMaterial({ color, gradientMap });
  return {
    body: make(PALETTE.body),
    limb: make(PALETTE.limb),
    band: make(PALETTE.band),
    plate: make(PALETTE.plate),
    handle: make(PALETTE.handle),
    error: make(PALETTE.error),
  };
}
