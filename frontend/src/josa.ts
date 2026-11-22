// 끝 글자 받침에 따라 조사를 고른다. 한글이 아닌 글자로 끝나면 받침 없는 쪽을 쓴다.
function finalOf(word: string): number {
  const code = word.trim().slice(-1).charCodeAt(0) - 0xac00
  return code >= 0 && code <= 11171 ? code % 28 : 0
}

/** 을/를, 이/가, 은/는처럼 받침 있을 때·없을 때 조사를 고른다. */
export function josa(word: string, withFinal: string, without: string): string {
  return finalOf(word) !== 0 ? withFinal : without
}

/** '로/으로': 받침이 없거나 ㄹ 받침이면 '로'. */
export function josaRo(word: string): string {
  const f = finalOf(word)
  return f === 0 || f === 8 ? '로' : '으로'
}
