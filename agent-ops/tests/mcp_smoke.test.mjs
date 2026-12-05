import assert from 'node:assert/strict';
import { dirname, join } from 'node:path';
import { test } from 'node:test';
import { fileURLToPath } from 'node:url';

import {
	buildChildEnv,
	createLineDecoder,
	encodeMessage,
	parseArgs,
	runSmoke,
	summariseResult,
} from '../scripts/mcp_smoke.mjs';

const server = join(dirname(fileURLToPath(import.meta.url)), 'fixtures', 'echo_mcp_server.mjs');
const command = [process.execPath, server];

test('encodeMessage writes exactly one line per message', () => {
	const line = encodeMessage({ jsonrpc: '2.0', id: 1, method: 'x', params: { text: 'a\nb' } });
	assert.equal(line.endsWith('\n'), true);
	assert.equal(line.indexOf('\n'), line.length - 1);
	assert.deepEqual(JSON.parse(line).params, { text: 'a\nb' });
});

test('decoder reassembles messages split across chunks', () => {
	const seen = [];
	const decode = createLineDecoder((message) => seen.push(message));
	decode(Buffer.from('{"id":1,"res'));
	decode(Buffer.from('ult":{}}\n{"id":2,"result":{}}\r\n{"id":3'));
	assert.deepEqual(seen.map((m) => m.id), [1, 2]);
	decode(Buffer.from(',"result":{}}\n'));
	assert.deepEqual(seen.map((m) => m.id), [1, 2, 3]);
});

test('decoder routes non-JSON lines to the noise handler', () => {
	const seen = [];
	const noise = [];
	const decode = createLineDecoder(
		(message) => seen.push(message),
		(line) => noise.push(line),
	);
	decode(Buffer.from('server ready\n42\n\n{"id":7,"result":{}}\n'));
	assert.deepEqual(noise, ['server ready', '42']);
	assert.equal(seen.length, 1);
});

test('parseArgs splits options from the server command', () => {
	const options = parseArgs(['--call', 'echo', '{"text":"hi"}', '--timeout', '500', '--', 'npx', 'srv']);
	assert.deepEqual(options.calls, [{ name: 'echo', arguments: { text: 'hi' } }]);
	assert.equal(options.timeoutMs, 500);
	assert.deepEqual(options.command, ['npx', 'srv']);
});

test('parseArgs rejects bad input', () => {
	assert.throws(() => parseArgs(['--call', 'echo', '{"text":"hi"}']), /no server command/);
	assert.throws(() => parseArgs(['--call', 'echo', 'not-json', '--', 'x']), /not valid JSON/);
	assert.throws(() => parseArgs(['--call', 'echo', '[1]', '--', 'x']), /must be a JSON object/);
	assert.throws(() => parseArgs(['--nope', '--', 'x']), /unknown option/);
});

test('summariseResult truncates long text and reports errors', () => {
	const summary = summariseResult({ content: [{ type: 'text', text: 'x'.repeat(50) }] }, 10);
	assert.equal(summary.textLength, 50);
	assert.equal(summary.text, `${'x'.repeat(10)}…`);
	assert.equal(summariseResult({ isError: true, content: [] }).isError, true);
});

test('handshake, tool list and a tool call against a real stdio server', async () => {
	const report = await runSmoke({
		command,
		calls: [{ name: 'echo', arguments: { text: 'hello' } }],
		timeoutMs: 10_000,
	});
	assert.equal(report.ok, true);
	assert.equal(report.server.name, 'echo');
	assert.equal(report.toolCount, 3);
	assert.equal(report.calls[0].text, 'hello');
	assert.deepEqual(report.nonJsonStdoutLines, ['starting echo server']);
});

test('a tool that reports isError fails the smoke run', async () => {
	const report = await runSmoke({
		command,
		calls: [{ name: 'boom', arguments: {} }],
		timeoutMs: 10_000,
	});
	assert.equal(report.ok, false);
	assert.equal(report.calls[0].isError, true);
});

test('a command that cannot start is reported, not thrown', async () => {
	const report = await runSmoke({
		command: ['agent-ops-no-such-binary'],
		calls: [],
		timeoutMs: 5_000,
	});
	assert.equal(report.ok, false);
	assert.match(report.error, /cannot start server|exited early/);
});

test('buildChildEnv keeps the base list and explicit names, drops everything else', () => {
	const parent = { PATH: '/bin', HTTPS_PROXY: 'http://p', GITHUB_TOKEN: 't', N8N_API_KEY: 'k' };
	assert.deepEqual(buildChildEnv(parent), { PATH: '/bin', HTTPS_PROXY: 'http://p' });
	assert.deepEqual(buildChildEnv(parent, { passEnv: ['N8N_API_KEY', 'MISSING'] }), {
		PATH: '/bin',
		HTTPS_PROXY: 'http://p',
		N8N_API_KEY: 'k',
	});
	assert.deepEqual(buildChildEnv(parent, { env: { PATH: '/x', MODE: 'a=b' } }), {
		PATH: '/x',
		HTTPS_PROXY: 'http://p',
		MODE: 'a=b',
	});
	assert.equal(buildChildEnv(parent, { inheritEnv: true }).GITHUB_TOKEN, 't');
});

test('parseArgs reads environment options', () => {
	const options = parseArgs(['--env', 'A=1=2', '--pass-env', 'B', '--inherit-env', '--', 'x']);
	assert.deepEqual(options.env, { A: '1=2' });
	assert.deepEqual(options.passEnv, ['B']);
	assert.equal(options.inheritEnv, true);
	assert.equal(parseArgs(['--', 'x']).inheritEnv, false);
	assert.throws(() => parseArgs(['--env', 'novalue', '--', 'x']), /NAME=VALUE/);
	assert.throws(() => parseArgs(['--env', '=v', '--', 'x']), /NAME=VALUE/);
	assert.throws(() => parseArgs(['--pass-env', 'A=1', '--', 'x']), /variable name/);
});

test('the server receives only allow-listed and explicitly named variables', async () => {
	const names = ['AGENT_OPS_SECRET', 'AGENT_OPS_PASSED', 'AGENT_OPS_SET', 'PATH'];
	const parentEnv = { ...process.env, AGENT_OPS_SECRET: 's', AGENT_OPS_PASSED: 'p' };
	const run = (extra) =>
		runSmoke({
			command,
			calls: [{ name: 'env', arguments: { names } }],
			timeoutMs: 10_000,
			parentEnv,
			...extra,
		});
	const scrubbed = await run({ env: { AGENT_OPS_SET: '1' }, passEnv: ['AGENT_OPS_PASSED'] });
	assert.deepEqual(JSON.parse(scrubbed.calls[0].text), [
		'AGENT_OPS_PASSED',
		'AGENT_OPS_SET',
		'PATH',
	]);
	const inherited = await run({ inheritEnv: true });
	assert.deepEqual(JSON.parse(inherited.calls[0].text), [
		'AGENT_OPS_SECRET',
		'AGENT_OPS_PASSED',
		'PATH',
	]);
});
