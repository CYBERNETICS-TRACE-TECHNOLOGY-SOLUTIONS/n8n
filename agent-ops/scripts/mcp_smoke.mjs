#!/usr/bin/env node
/**
 * Smoke test for a stdio MCP server.
 *
 * Starts the server, completes the MCP handshake, lists its tools, optionally
 * calls some of them, and prints one JSON report. Exits non-zero when the
 * handshake, the tool list, or any requested call fails.
 *
 * Usage:
 *   mcp_smoke.mjs [--call <tool> '<json-args>']... [--out report.json]
 *                 [--timeout <ms>] [--env NAME=VALUE]... [--pass-env NAME]...
 *                 [--inherit-env] -- <command> [args...]
 *
 * The server does not inherit this process's environment. It receives a short
 * list of non-secret variables (PATH, HOME, proxy and CA settings), anything
 * set with --env, and anything named with --pass-env. --inherit-env restores
 * full inheritance and is meant for servers you wrote yourself.
 *
 * Example:
 *   mcp_smoke.mjs --env MCP_MODE=stdio --call search_nodes '{"query":"slack"}' \
 *     -- npx n8n-mcp
 */

import { spawn } from 'node:child_process';
import { writeFileSync } from 'node:fs';
import { pathToFileURL } from 'node:url';

export const PROTOCOL_VERSION = '2024-11-05';

/** One JSON-RPC message per line; the stdio transport forbids embedded newlines. */
export function encodeMessage(message) {
	const text = JSON.stringify(message);
	if (text.includes('\n')) throw new Error('message must not contain a newline');
	return `${text}\n`;
}

/**
 * Turns a stream of chunks into parsed messages. Chunks may split a line
 * anywhere; lines that are not JSON (server log noise) go to `onNoise`.
 */
export function createLineDecoder(onMessage, onNoise = () => {}) {
	let buffer = '';
	return (chunk) => {
		buffer += chunk.toString('utf8');
		let newline = buffer.indexOf('\n');
		while (newline !== -1) {
			const line = buffer.slice(0, newline).replace(/\r$/, '');
			buffer = buffer.slice(newline + 1);
			if (line.trim() !== '') {
				let parsed;
				try {
					parsed = JSON.parse(line);
				} catch {
					parsed = undefined;
				}
				if (parsed !== null && typeof parsed === 'object') onMessage(parsed);
				else onNoise(line);
			}
			newline = buffer.indexOf('\n');
		}
	};
}

/** Variables a server needs to start and reach the network; none carry credentials. */
export const BASE_ENV_NAMES = [
	'PATH',
	'HOME',
	'USER',
	'SHELL',
	'LANG',
	'LC_ALL',
	'TERM',
	'TMPDIR',
	'TMP',
	'TEMP',
	'SYSTEMROOT',
	'APPDATA',
	'HTTP_PROXY',
	'HTTPS_PROXY',
	'NO_PROXY',
	'http_proxy',
	'https_proxy',
	'no_proxy',
	'npm_config_https_proxy',
	'npm_config_proxy',
	'npm_config_noproxy',
	'NPM_CONFIG_USERCONFIG',
	'NODE_EXTRA_CA_CERTS',
	'NODE_OPTIONS',
	'SSL_CERT_FILE',
	'SSL_CERT_DIR',
];

/**
 * Builds the environment handed to the server: the base list and `passEnv`
 * names copied from `parentEnv` when present, then `env` on top.
 */
export function buildChildEnv(parentEnv, { env = {}, passEnv = [], inheritEnv = false } = {}) {
	if (inheritEnv) return { ...parentEnv, ...env };
	const child = {};
	for (const name of [...BASE_ENV_NAMES, ...passEnv]) {
		if (parentEnv[name] !== undefined) child[name] = parentEnv[name];
	}
	return { ...child, ...env };
}

export function parseArgs(argv) {
	const options = {
		calls: [],
		out: undefined,
		timeoutMs: 60_000,
		command: [],
		env: {},
		passEnv: [],
		inheritEnv: false,
	};
	const separator = argv.indexOf('--');
	const own = separator === -1 ? argv : argv.slice(0, separator);
	options.command = separator === -1 ? [] : argv.slice(separator + 1);
	for (let i = 0; i < own.length; i++) {
		const flag = own[i];
		if (flag === '--call') {
			const name = own[++i];
			const raw = own[++i];
			if (name === undefined || raw === undefined) {
				throw new Error('--call needs a tool name and a JSON argument object');
			}
			let args;
			try {
				args = JSON.parse(raw);
			} catch {
				throw new Error(`--call ${name}: arguments are not valid JSON`);
			}
			if (args === null || typeof args !== 'object' || Array.isArray(args)) {
				throw new Error(`--call ${name}: arguments must be a JSON object`);
			}
			options.calls.push({ name, arguments: args });
		} else if (flag === '--out') {
			options.out = own[++i];
			if (options.out === undefined) throw new Error('--out needs a file path');
		} else if (flag === '--timeout') {
			options.timeoutMs = Number(own[++i]);
			if (!Number.isFinite(options.timeoutMs) || options.timeoutMs <= 0) {
				throw new Error('--timeout needs a positive number of milliseconds');
			}
		} else if (flag === '--env') {
			const pair = own[++i] ?? '';
			const equals = pair.indexOf('=');
			if (equals < 1) throw new Error('--env needs NAME=VALUE');
			options.env[pair.slice(0, equals)] = pair.slice(equals + 1);
		} else if (flag === '--pass-env') {
			const name = own[++i];
			if (name === undefined || name === '' || name.includes('=')) {
				throw new Error('--pass-env needs a variable name');
			}
			options.passEnv.push(name);
		} else if (flag === '--inherit-env') {
			options.inheritEnv = true;
		} else {
			throw new Error(`unknown option: ${flag}`);
		}
	}
	if (options.command.length === 0) {
		throw new Error('no server command given; put it after --');
	}
	return options;
}

/** Shortens a tool result so the report stays readable. */
export function summariseResult(result, limit = 600) {
	const text = (result?.content ?? [])
		.filter((part) => part?.type === 'text' && typeof part.text === 'string')
		.map((part) => part.text)
		.join('\n');
	return {
		isError: result?.isError === true,
		textLength: text.length,
		text: text.length > limit ? `${text.slice(0, limit)}…` : text,
	};
}

export async function runSmoke({
	command,
	calls,
	timeoutMs,
	env = {},
	passEnv = [],
	inheritEnv = false,
	parentEnv = process.env,
}) {
	const child = spawn(command[0], command.slice(1), {
		stdio: ['pipe', 'pipe', 'pipe'],
		env: buildChildEnv(parentEnv, { env, passEnv, inheritEnv }),
	});
	const pending = new Map();
	const noise = [];
	let nextId = 1;
	let stderr = '';
	let exited = false;

	const fail = (error) => {
		for (const { reject } of pending.values()) reject(error);
		pending.clear();
	};

	child.on('error', (error) => fail(new Error(`cannot start server: ${error.message}`)));
	child.on('exit', (code, signal) => {
		exited = true;
		fail(new Error(`server exited early (code ${code}, signal ${signal})`));
	});
	child.stdin.on('error', () => {});
	child.stderr.on('data', (chunk) => {
		stderr = (stderr + chunk.toString('utf8')).slice(-2000);
	});
	child.stdout.on(
		'data',
		createLineDecoder(
			(message) => {
				const waiter = pending.get(message.id);
				if (waiter === undefined) return;
				pending.delete(message.id);
				if (message.error) {
					waiter.reject(new Error(`${waiter.method}: ${message.error.message}`));
				} else {
					waiter.resolve(message.result);
				}
			},
			(line) => noise.push(line.slice(0, 200)),
		),
	);

	const request = (method, params) =>
		new Promise((resolve, reject) => {
			const id = nextId++;
			const timer = setTimeout(() => {
				pending.delete(id);
				reject(new Error(`${method}: no response within ${timeoutMs} ms`));
			}, timeoutMs);
			pending.set(id, {
				method,
				resolve: (value) => {
					clearTimeout(timer);
					resolve(value);
				},
				reject: (error) => {
					clearTimeout(timer);
					reject(error);
				},
			});
			child.stdin.write(encodeMessage({ jsonrpc: '2.0', id, method, params }));
		});

	const report = { command: command.join(' '), ok: false, calls: [] };
	try {
		const init = await request('initialize', {
			protocolVersion: PROTOCOL_VERSION,
			capabilities: {},
			clientInfo: { name: 'agent-ops-mcp-smoke', version: '1.0.0' },
		});
		report.server = init.serverInfo;
		report.protocolVersion = init.protocolVersion;
		child.stdin.write(encodeMessage({ jsonrpc: '2.0', method: 'notifications/initialized' }));

		const tools = [];
		let cursor;
		do {
			const page = await request('tools/list', cursor ? { cursor } : {});
			tools.push(...(page.tools ?? []));
			cursor = page.nextCursor;
		} while (cursor);
		report.toolCount = tools.length;
		report.tools = tools;

		let callsOk = true;
		for (const call of calls) {
			try {
				const summary = summariseResult(await request('tools/call', call));
				report.calls.push({ name: call.name, arguments: call.arguments, ...summary });
				if (summary.isError) callsOk = false;
			} catch (error) {
				callsOk = false;
				report.calls.push({ name: call.name, arguments: call.arguments, error: error.message });
			}
		}
		report.ok = tools.length > 0 && callsOk;
	} catch (error) {
		report.error = error.message;
	} finally {
		if (noise.length > 0) report.nonJsonStdoutLines = noise.slice(0, 5);
		if (!report.ok && stderr !== '') report.stderrTail = stderr;
		if (!exited) child.kill();
	}
	return report;
}

async function main() {
	let options;
	try {
		options = parseArgs(process.argv.slice(2));
	} catch (error) {
		console.error(`error: ${error.message}`);
		process.exit(2);
	}
	const report = await runSmoke(options);
	const text = `${JSON.stringify(report, null, 2)}\n`;
	if (options.out) writeFileSync(options.out, text);
	else process.stdout.write(text);
	process.exit(report.ok ? 0 : 1);
}

if (process.argv[1] && import.meta.url === pathToFileURL(process.argv[1]).href) {
	await main();
}
