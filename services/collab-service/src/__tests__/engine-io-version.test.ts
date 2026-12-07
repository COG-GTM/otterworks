import * as fs from 'fs';
import * as path from 'path';

// CVE-2026-137200: Engine.IO < 6.6.12 can crash the process on malformed input.
const MIN_ENGINE_IO = [6, 6, 12];

const isAtLeast = (version: string, min: number[]): boolean => {
  const [release, prerelease] = version.split('-');
  const parts = release.split('.').map(Number);
  for (let i = 0; i < min.length; i++) {
    if (parts[i] !== min[i]) return parts[i] > min[i];
  }
  // A prerelease of the minimum (e.g. 6.6.12-rc.1) ranks below 6.6.12.
  return prerelease === undefined;
};

const serviceRoot = path.resolve(__dirname, '../..');

describe('engine.io CVE-2026-137200 guard', () => {
  it('locks engine.io at a fixed version', () => {
    const lock = JSON.parse(
      fs.readFileSync(path.join(serviceRoot, 'package-lock.json'), 'utf8'),
    );
    const engineIoEntries = Object.entries(
      lock.packages as Record<string, { version: string }>,
    ).filter(
      ([key]) =>
        key === 'node_modules/engine.io' || key.endsWith('/node_modules/engine.io'),
    );

    expect(engineIoEntries.length).toBeGreaterThan(0);
    for (const [key, { version }] of engineIoEntries) {
      expect({ key, version, fixed: isAtLeast(version, MIN_ENGINE_IO) }).toEqual({
        key,
        version,
        fixed: true,
      });
    }
  });

  it('resolves a fixed engine.io from socket.io at runtime', () => {
    const socketIoDir = path.dirname(require.resolve('socket.io/package.json'));
    const engineIoPkg = [socketIoDir, serviceRoot]
      .map((dir) => path.join(dir, 'node_modules/engine.io/package.json'))
      .find((candidate) => fs.existsSync(candidate)) as string;
    const { version } = JSON.parse(fs.readFileSync(engineIoPkg, 'utf8'));

    expect(isAtLeast(version, MIN_ENGINE_IO)).toBe(true);
  });
});
