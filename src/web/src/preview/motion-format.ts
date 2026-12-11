/**
 * 動作檔（motions/<id>.json）的格式。格式說明正本是 motions/README.md 與 motions/motion.schema.json；
 * schema 檔由這裡的 motionSchema 匯出（src/web/scripts/export-motion-schema.ts），不要手改。
 *
 * 這個檔也會被 Node 直接執行（匯出腳本），所以 import 要寫副檔名、只能用可以直接拿掉的型別語法。
 */
import { z } from 'zod';
import { JOINT_NAMES } from './joints.ts';

/** 一個動作檔最多幾個位元組（UTF-8）。ROY-598 9A：每個動作小於 5 KB。 */
export const MAX_MOTION_BYTES = 5120;

const id = z.string().regex(/^[a-z][a-z0-9_]*$/);
const bilingual = z.strictObject({ en: z.string().min(1), zh: z.string().min(1) }).meta({ id: 'motion_bilingual' });
const degrees = z.number().int().min(-180).max(180);

/** 只列有動的關節：`[x, y, z]` 歐拉角（整數度、XYZ 順序），相對站姿。 */
export const jointAnglesSchema = z
  .partialRecord(z.enum(JOINT_NAMES), z.tuple([degrees, degrees, degrees]))
  .describe('Only joints that move. [x, y, z] Euler angles in integer degrees, XYZ order, relative to the rest pose.');

const keyframe = z.strictObject({
  phase: z.number().min(0).lt(1).describe('Progress through one rep, 0 <= phase < 1.'),
  joints: jointAnglesSchema,
});

const keyframes = z
  .array(keyframe)
  .min(2)
  .describe('First phase is 0, phases strictly increase; the last keyframe blends back into the first at phase 1.')
  .superRefine((frames, ctx) => {
    if (frames[0]?.phase !== 0) ctx.addIssue({ code: 'custom', message: 'the first keyframe must have phase 0', path: [0, 'phase'] });
    frames.forEach((frame, i) => {
      if (i > 0 && frame.phase <= frames[i - 1].phase)
        ctx.addIssue({ code: 'custom', message: 'phases must strictly increase', path: [i, 'phase'] });
    });
  })
  // 有 id 的片段在 schema 檔裡放進 $defs，正確版和 errors[] 共用一份；id 加 motion_ 免得跟 contracts 的撞名。
  .meta({ id: 'motion_keyframes' });

export const motionSchema = z
  .strictObject({
    $schema: z.string().optional(),
    id: id.describe('Motion id; the file name is <id>.json.'),
    name: bilingual,
    source: z
      .strictObject({ url: z.url({ protocol: /^https?$/ }), read_at: z.iso.date() })
      .describe('Where the form comes from; same {url, read_at} shape as the standards sources.'),
    loop_sec: z.number().positive().max(60).describe('Seconds for one rep (phase 0 to 1).'),
    prop: z
      .strictObject({
        kind: z.literal('dumbbell'),
        hands: z.enum(['both', 'left', 'right']),
        grip: z.enum(['supinated', 'neutral', 'pronated']),
      })
      .nullable()
      .describe('What the figure holds and how; null = nothing.'),
    keyframes,
    errors: z
      .array(z.strictObject({ id, name: bilingual, keyframes }))
      .describe('Common-mistake variants, each a full set of keyframes (filled by D9a3).'),
  })
  .meta({
    title: 'GroundedCoach motion file',
    description: `Key poses of one exercise for the 3D figure. Files must also be at most ${MAX_MOTION_BYTES} bytes (checked by parseMotion, not expressible here).`,
  });

export type Motion = z.infer<typeof motionSchema>;
export type Keyframe = z.infer<typeof keyframe>;
export type JointAngles = z.infer<typeof jointAnglesSchema>;

/** 動作檔不合格式。`message` 列出每個問題和它在檔案裡的位置。 */
export class MotionFormatError extends Error {
  name = 'MotionFormatError';
}

/** 讀一個動作檔的原文（要原文才量得到位元組數）；不合格式就丟 MotionFormatError。 */
export function parseMotion(text: string): Motion {
  const bytes = new TextEncoder().encode(text).length;
  if (bytes > MAX_MOTION_BYTES) throw new MotionFormatError(`動作檔 ${bytes} 位元組，超過上限 ${MAX_MOTION_BYTES}`);
  let data: unknown;
  try {
    data = JSON.parse(text);
  } catch (err) {
    throw new MotionFormatError(`動作檔不是合法的 JSON：${(err as Error).message}`);
  }
  const parsed = motionSchema.safeParse(data);
  if (!parsed.success) throw new MotionFormatError(`動作檔格式不對：\n${z.prettifyError(parsed.error)}`);
  return parsed.data;
}

/** 格式匯出成 JSON Schema（motions/motion.schema.json 的內容）。 */
export function motionJsonSchema(): Record<string, unknown> {
  return z.toJSONSchema(motionSchema, { target: 'draft-2020-12' });
}
