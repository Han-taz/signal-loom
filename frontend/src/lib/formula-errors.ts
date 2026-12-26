/** `FormulaErrorCode` of the server (`workflow/formula.py`) in words. */
export const FORMULA_ERRORS: Record<string, readonly [ko: string, en: string]> = {
  too_long: ["수식이 너무 깁니다. 500자까지 쓸 수 있습니다.", "The formula is too long. Use up to 500 characters."],
  too_many_nodes: ["수식이 너무 복잡합니다. 조건을 나눠 블록 두 개로 만드세요.", "The formula is too complex. Split it into two blocks."],
  too_deep: ["괄호가 너무 많이 겹쳤습니다.", "The parentheses are nested too deeply."],
  unexpected_character: ["쓸 수 없는 글자입니다.", "This character is not allowed."],
  unexpected_token: ["여기에 올 수 없는 말입니다. 빠진 괄호나 부호가 없는지 보세요.", "This does not fit here. Look for a missing parenthesis or operator."],
  unknown_name: ["모르는 말입니다. 아래에 있는 말만 쓸 수 있습니다.", "This word is not known. Use only the words below."],
  wrong_type: ["숫자가 올 자리에 조건이 있거나, 조건이 올 자리에 숫자가 있습니다.", "A condition stands where a number is needed, or the other way round."],
  wrong_argument_count: ["괄호 안에 넣은 값의 개수가 맞지 않습니다.", "The number of values in the parentheses is wrong."],
  invalid_period: ["기간은 정수여야 하고 500까지 쓸 수 있습니다.", "The period must be a whole number up to 500."],
  invalid_shift: ["며칠 전인지는 [1]처럼 정수로 적으세요.", "Write how many days ago as a whole number, such as [1]."],
  no_market_data: ["가격이나 거래량이 하나는 들어가야 합니다.", "The formula must use a price or the volume."],
};
