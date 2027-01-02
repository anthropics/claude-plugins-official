import { GrammyError } from 'grammy'

export type EditMessageApi = {
  editMessageText: (
    chatId: string,
    messageId: number,
    text: string,
    other?: { parse_mode?: 'MarkdownV2' },
  ) => Promise<{ message_id: number } | true>
  editMessageCaption: (
    chatId: string,
    messageId: number,
    other: { caption: string; parse_mode?: 'MarkdownV2' },
  ) => Promise<{ message_id: number } | true>
}

export async function editMessageTextOrCaption(
  api: EditMessageApi,
  chatId: string,
  messageId: number,
  text: string,
  parseMode?: 'MarkdownV2',
): Promise<{ message_id: number } | true> {
  const other = parseMode ? { parse_mode: parseMode } : undefined
  try {
    return await api.editMessageText(chatId, messageId, text, ...(other ? [other] : []))
  } catch (err) {
    if (!(err instanceof GrammyError) || !err.description.includes('there is no text in the message')) {
      throw err
    }
    return api.editMessageCaption(chatId, messageId, { caption: text, ...other })
  }
}
