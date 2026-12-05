#!/usr/bin/env node
// Minimal stdio MCP server used only by the smoke-client tests.
// It logs one non-JSON line on stdout first, as some real servers do.
import { createInterface } from 'node:readline';

process.stdout.write('starting echo server\n');

const tools = [
	{
		name: 'echo',
		description: 'Returns the text it was given.',
		inputSchema: { type: 'object', properties: { text: { type: 'string' } }, required: ['text'] },
	},
	{
		name: 'env',
		description: 'Reports which of the named environment variables are set.',
		inputSchema: { type: 'object', properties: { names: { type: 'array' } }, required: ['names'] },
	},
	{ name: 'boom', description: 'Always fails.', inputSchema: { type: 'object', properties: {} } },
];

const send = (message) => process.stdout.write(`${JSON.stringify(message)}\n`);

createInterface({ input: process.stdin }).on('line', (line) => {
	const message = JSON.parse(line);
	if (message.id === undefined) return;
	const reply = (result) => send({ jsonrpc: '2.0', id: message.id, result });
	if (message.method === 'initialize') {
		reply({
			protocolVersion: message.params.protocolVersion,
			capabilities: { tools: {} },
			serverInfo: { name: 'echo', version: '0.0.1' },
		});
	} else if (message.method === 'tools/list') {
		reply({ tools });
	} else if (message.method === 'tools/call' && message.params.name === 'echo') {
		reply({ content: [{ type: 'text', text: message.params.arguments.text }] });
	} else if (message.method === 'tools/call' && message.params.name === 'env') {
		const set = message.params.arguments.names.filter((name) => process.env[name] !== undefined);
		reply({ content: [{ type: 'text', text: JSON.stringify(set) }] });
	} else if (message.method === 'tools/call') {
		reply({ content: [{ type: 'text', text: 'failed' }], isError: true });
	} else {
		send({ jsonrpc: '2.0', id: message.id, error: { code: -32601, message: 'no such method' } });
	}
});
