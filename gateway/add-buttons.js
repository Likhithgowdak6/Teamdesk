/**
 * Add WhatsApp reply buttons to OpenWA 0.41.2, on its Baileys engine.
 *
 *  1. POST /api/sessions/:sessionId/messages/send-buttons, built like the send-poll route next to it. A tap comes back
 *     as an ordinary message.received whose `button` holds the ID given here.
 *  2. Baileys 7.2.0 leaves `v="9"` off the tag sent with a button message, and phones then hide the buttons.
 *     From WhiskeySockets/Baileys#3199, released in 7.3.0.
 *  3. Baileys 7.2.0 believes the phone number claimed in an incoming call, so a stranger could pass for someone else.
 *     Teamdesk knows people by their number. From GHSA-gr39-hf76-ppfv, released in 7.2.2.
 *
 * Every edit must match exactly once, so another OpenWA version stops the build instead of shipping half patched.
 */
'use strict';
const fs = require('fs');
const path = require('path');

const ROOT = path.join(__dirname, '..');
const BAILEYS = 'node_modules/@whiskeysockets/baileys/lib';

function edit(file, ...changes) {
    const target = path.join(ROOT, file);
    let source = fs.readFileSync(target, 'utf8');
    for (const [find, replace] of changes) {
        const parts = source.split(find);
        if (parts.length !== 2)
            throw new Error(`${file}: expected one match, found ${parts.length - 1}, for: ${find.slice(0, 80)}`);
        source = parts.join(replace);
    }
    fs.writeFileSync(target, source);
}

/** The text from `start` up to and including `end`, for edits that reuse or remove a whole block. */
function block(file, start, end) {
    const source = fs.readFileSync(path.join(ROOT, file), 'utf8');
    const from = source.indexOf(start), to = source.indexOf(end, from);
    if (from < 0 || to < 0)
        throw new Error(`${file}: block not found: ${start.slice(0, 80)}`);
    return source.slice(from, to + end.length);
}

for (const [name, version] of [['.', '0.41.2'], ['node_modules/@whiskeysockets/baileys', '7.2.0']]) {
    const found = JSON.parse(fs.readFileSync(path.join(ROOT, name, 'package.json'), 'utf8')).version;
    if (found !== version)
        throw new Error(`${name}: expected version ${version}, found ${found}`);
}

// 2. Show the buttons.
edit(`${BAILEYS}/Utils/interactive-messages.js`, ['attrs: { name: nativeFlowName }', "attrs: { v: '9', name: MIXED_NATIVE_FLOW }"]);

// 3. Don't learn who someone is from a call.
const calls = `${BAILEYS}/Socket/messages-recv.js`;
edit(calls, [block(calls, '                    const callerPnUser = call.callerPn && (',
    "'failed to store call caller LID mapping'));\n                    }\n"), '']);

// 1. The route, from the engine outwards.
edit('dist/engine/adapters/baileys-messaging.js', ['    async sendPollMessage(chatId, poll) {', `    async sendButtonsMessage(chatId, { text, buttons }) {
        const socket = this.ensureReadyToSend();
        return this.sendContent(chatId, {
            interactive: {
                body: text,
                nativeFlow: { buttons: buttons.map(button => ({ type: 'quick_reply', id: button.id, text: button.text })) },
            },
        }, undefined, socket);
    }
    async sendPollMessage(chatId, poll) {`]);
edit('dist/engine/adapters/baileys.adapter.js', ['    async sendPollMessage(chatId, poll) {', `    async sendButtonsMessage(chatId, message) {
        return this.messaging.sendButtonsMessage(chatId, message);
    }
    async sendPollMessage(chatId, poll) {`]);
edit('dist/modules/message/message-send.service.js', ['    async sendPoll(sessionId, dto) {', `    async sendButtons(sessionId, dto) {
        const { message, finalDto, engine, initiatedDuringMessageSent } = await this.applySendingGate(sessionId, 'text', dto, finalDto => ({
            chatId: finalDto.chatId,
            body: finalDto.text,
            type: 'text',
            metadata: { buttons: finalDto.buttons.map(({ id, text }) => ({ id, text })) },
        }));
        let result;
        try {
            result = await this.runEngineSend(sessionId, initiatedDuringMessageSent, () => {
                if (typeof engine.sendButtonsMessage !== 'function')
                    throw new engine_not_supported_error_1.EngineNotSupportedError('sendButtonsMessage');
                return engine.sendButtonsMessage(finalDto.chatId, { text: finalDto.text, buttons: finalDto.buttons });
            });
        }
        catch (error) {
            return this.failSend(sessionId, 'text', message, finalDto, error);
        }
        return this.persistSentState(message, result);
    }
    async sendPoll(sessionId, dto) {`]);
edit('dist/modules/message/message.service.js', ['    sendPoll(sessionId, dto) {', `    sendButtons(sessionId, dto) {
        return this.sender.sendButtons(sessionId, dto);
    }
    sendPoll(sessionId, dto) {`]);

const controller = 'dist/modules/message/message.controller.js';
const poll = block(controller, "__decorate([\n    (0, auth_decorators_1.ChatScoped)('fenced'),\n    (0, auth_decorators_1.Capability)" +
    "(api_key_permissions_1.ApiKeyCapability.MESSAGES_SEND),\n    (0, common_1.Post)('send-poll'),", 'MessageController.prototype, "sendPoll", null);\n');
let buttons = poll;
for (const [find, replace] of [["'send-poll'", "'send-buttons'"], ['Send a native WhatsApp poll', 'Send a message with reply buttons'],
    ['Poll sent', 'Message sent'], [', examples: dto_1.SEND_POLL_BODY_EXAMPLES', ''], ['"sendPoll"', '"sendButtons"'],
    [/wwebjsRefuses501\([^\n]*\),\n/, "'Only the Baileys engine can send reply buttons',\n"], [/SendPollDto/g, 'SendButtonsDto']]) {
    const next = buttons.replace(find, replace);
    if (next === buttons)
        throw new Error(`${controller}: nothing to replace for ${find}`);
    buttons = next;
}
edit(controller, [poll, buttons + poll], ['    async sendPoll(sessionId, dto) {', `    async sendButtons(sessionId, dto) {
        return this.messageService.sendButtons(sessionId, dto);
    }
    async sendPoll(sessionId, dto) {`]);

edit('dist/modules/message/dto/message-actions.dto.js', ['class SendPollDto {', `class ReplyButtonDto {
    id;
    text;
}
exports.ReplyButtonDto = ReplyButtonDto;
for (const [name, description, limit] of [['id', 'Returned as button.id when it is tapped', 256], ['text', 'What the button says', 100]]) {
    __decorate([
        (0, swagger_1.ApiProperty)({ description, maxLength: limit }),
        (0, strict_boolean_1.ToStrictString)(),
        (0, class_validator_1.IsString)(),
        (0, class_validator_1.IsNotEmpty)(),
        (0, class_validator_1.MaxLength)(limit),
        __metadata("design:type", String)
    ], ReplyButtonDto.prototype, name, void 0);
}
class SendButtonsDto {
    chatId;
    text;
    buttons;
}
exports.SendButtonsDto = SendButtonsDto;
__decorate([
    (0, swagger_1.ApiProperty)({ description: 'Chat ID (e.g. 628123456789@c.us)', maxLength: send_message_dto_1.CHAT_ID_MAX_LENGTH }),
    (0, strict_boolean_1.ToStrictString)(),
    (0, class_validator_1.IsString)(),
    (0, class_validator_1.IsNotEmpty)(),
    (0, class_validator_1.MaxLength)(send_message_dto_1.CHAT_ID_MAX_LENGTH),
    (0, class_validator_1.Matches)(send_message_dto_1.CHAT_JID_PATTERN, { message: send_message_dto_1.CHAT_JID_MESSAGE }),
    __metadata("design:type", String)
], SendButtonsDto.prototype, "chatId", void 0);
__decorate([
    (0, swagger_1.ApiProperty)({ description: 'The message above the buttons', maxLength: 1024 }),
    (0, strict_boolean_1.ToStrictString)(),
    (0, class_validator_1.IsString)(),
    (0, class_validator_1.IsNotEmpty)(),
    (0, class_validator_1.MaxLength)(1024),
    __metadata("design:type", String)
], SendButtonsDto.prototype, "text", void 0);
__decorate([
    (0, swagger_1.ApiProperty)({ description: 'WhatsApp shows three, or two and a list of all of them', type: [ReplyButtonDto], minItems: 1, maxItems: 10 }),
    (0, class_validator_1.IsArray)(),
    (0, class_validator_1.ArrayMinSize)(1),
    (0, class_validator_1.ArrayMaxSize)(10),
    (0, class_validator_1.IsObject)({ each: true }),
    (0, class_validator_1.ValidateNested)({ each: true }),
    (0, require("class-transformer").Type)(() => ReplyButtonDto),
    __metadata("design:type", Array)
], SendButtonsDto.prototype, "buttons", void 0);
class SendPollDto {`]);

console.log('Reply buttons added.');
