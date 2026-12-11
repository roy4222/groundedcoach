/**
 * 把動作檔格式（src/preview/motion-format.ts）匯出成 motions/motion.schema.json。
 * 改了格式就重跑；sampler.test.ts 會比對兩邊，忘了跑測試會紅。
 *
 *   node src/web/scripts/export-motion-schema.ts      （在 repo 根目錄；Node 22.18 以上直接跑 .ts）
 */
import { writeFileSync } from 'node:fs';
import { fileURLToPath } from 'node:url';
import { motionJsonSchema } from '../src/preview/motion-format.ts';

const out = fileURLToPath(new URL('../../../motions/motion.schema.json', import.meta.url));
writeFileSync(out, `${JSON.stringify(motionJsonSchema(), null, 2)}\n`);
console.log(`wrote ${out}`);
