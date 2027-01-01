import { describe, expect, it } from 'vitest';
import { reportListened } from './listened';

describe('reportListened', () => {
  it('posts catalog and provider file refs to /api/listen/listened', async () => {
    const sent: string[] = [];
    await reportListened('dz:100', async (ref) => sent.push(ref));
    await reportListened('file:hitmoz:42', async (ref) => sent.push(ref));
    expect(sent).toEqual(['dz:100', 'file:hitmoz:42']);
  });

  it('skips library tracks and swallows endpoint errors', async () => {
    const sent: string[] = [];
    await reportListened('lib:track-uid', async (ref) => sent.push(ref));
    expect(sent).toEqual([]);
    await expect(reportListened('dz:100', async () => { throw new Error('429'); })).resolves.toBeUndefined();
  });
});
