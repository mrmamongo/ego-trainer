import assert from 'node:assert/strict';
import { test } from 'node:test';
import { bindVibeLogin, clearVibeLogin, hasVibeLogin, safeVibeUrl } from '../vibeAuth';

test('Vibe login is scoped to the authenticated Cogito URL and token', async () => {
    const values = new Map<string, unknown>();
    const state = {
        get: <T>(key: string) => values.get(key) as T | undefined,
        update: async (key: string, value: unknown) => { values.set(key, value); },
        keys: () => [...values.keys()],
    };
    assert.equal(hasVibeLogin(state, 'https://cogito.example', 'old-token'), false);
    await bindVibeLogin(state, 'https://cogito.example/', 'old-token');
    assert.equal(hasVibeLogin(state, 'https://cogito.example', 'old-token'), true);
    assert.equal(hasVibeLogin(state, 'https://cogito.example:8000', 'old-token'), false);
    assert.equal(hasVibeLogin(state, 'https://other.example', 'old-token'), false);
    assert.equal(hasVibeLogin(state, 'https://cogito.example', 'new-token'), false);
    assert.ok(!JSON.stringify([...values.values()]).includes('old-token'));
    await clearVibeLogin(state);
    assert.equal(hasVibeLogin(state, 'https://cogito.example', 'old-token'), false);
});

test('Vibe sends keys over HTTPS or loopback HTTP only', () => {
    assert.equal(safeVibeUrl('http://127.0.0.1:18080/v1/'), 'http://127.0.0.1:18080/v1');
    assert.throws(() => safeVibeUrl('http://cogito.example/v1'));
    assert.throws(() => safeVibeUrl('https://name:secret@cogito.example/v1'));
    assert.throws(() => safeVibeUrl('https://cogito.example/v1?secret=1'));
});
