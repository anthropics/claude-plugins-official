import { describe, expect, test } from 'bun:test'
import { GrammyError } from 'grammy'
import { editMessageTextOrCaption, type EditMessageApi } from './edit-message'

function makeGrammyError(description: string): GrammyError {
  return new GrammyError(
    `Call to 'editMessageText' failed! (400: ${description})`,
    { ok: false, error_code: 400, description },
    'editMessageText',
    {},
  )
}

describe('editMessageTextOrCaption', () => {
  test('edits text messages via editMessageText', async () => {
    const calls: string[] = []
    const api: EditMessageApi = {
      async editMessageText(chatId, messageId, text, other) {
        calls.push(`text:${chatId}:${messageId}:${text}:${other?.parse_mode ?? ''}`)
        return { message_id: messageId }
      },
      async editMessageCaption() {
        calls.push('caption')
        return { message_id: 99 }
      },
    }

    const res = await editMessageTextOrCaption(api, '123', 42, 'updated', 'MarkdownV2')
    expect(res).toEqual({ message_id: 42 })
    expect(calls).toEqual(['text:123:42:updated:MarkdownV2'])
  })

  test('falls back to editMessageCaption when message has no text (photo/document)', async () => {
    const calls: unknown[] = []
    const api: EditMessageApi = {
      async editMessageText() {
        throw makeGrammyError('Bad Request: there is no text in the message to edit')
      },
      async editMessageCaption(chatId, messageId, other) {
        calls.push({ chatId, messageId, other })
        return { message_id: messageId }
      },
    }

    const res = await editMessageTextOrCaption(api, '123', 55, 'new caption', 'MarkdownV2')
    expect(res).toEqual({ message_id: 55 })
    expect(calls).toEqual([
      { chatId: '123', messageId: 55, other: { caption: 'new caption', parse_mode: 'MarkdownV2' } },
    ])
  })

  test('rethrows unrelated GrammyError without calling editMessageCaption', async () => {
    let captionCalled = false
    const api: EditMessageApi = {
      async editMessageText() {
        throw makeGrammyError('Bad Request: message is not modified')
      },
      async editMessageCaption() {
        captionCalled = true
        return { message_id: 55 }
      },
    }

    await expect(editMessageTextOrCaption(api, '123', 55, 'same')).rejects.toThrow(
      'message is not modified',
    )
    expect(captionCalled).toBe(false)
  })
})
