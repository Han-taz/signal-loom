import type { Copy } from "@/lib/quant-text";

/**
 * Why a stored test no longer counts. An update of the app improves the checks and makes every
 * stored test old at once, which is normal and must not read as something the owner broke.
 */
export function staleReason(revision: number | undefined, testedRevision: number | null | undefined, t: Copy): string {
  return revision !== undefined && revision === testedRevision
    ? t("앱의 검사 방법이 나아져서 다시 검증할 차례입니다. 규칙은 그대로이고 고장이 아닙니다.", "The app's checks got better, so it is time to test again. The rule is unchanged and nothing is broken.")
    : t("마지막 검증 뒤에 규칙이나 검사 방법이 바뀌었습니다.", "The rule or the checks changed after the last test.");
}
