import { SelectableCard } from "@astryxdesign/core/SelectableCard";
import { SelectableCardGroup } from "@astryxdesign/core/SelectableCardGroup";
import { Text } from "@astryxdesign/core/Text";
import { VStack } from "@astryxdesign/core/VStack";

import { useI18n } from "@/design-system/i18n";
import { STOCKS } from "@/lib/plain-strategy";

interface StockPickerProps {
  value: string | null;
  onChange: (ticker: string) => void;
  manual?: boolean;
}

export function StockPicker({ value, onChange, manual }: StockPickerProps) {
  const { locale } = useI18n();
  const ko = locale === "ko";
  const other = ko ? "다른 종목" : "Other stock";
  return (
    <SelectableCardGroup value={value} onChange={onChange} label={ko ? "종목 선택" : "Choose a stock"} isLabelHidden>
      {STOCKS.map((stock) => (
        <SelectableCard key={stock.ticker} label={stock[locale]} value={stock.ticker} padding={3} className="flex-1 basis-32">
          <VStack gap={1}>
            <Text weight="semibold">{stock[locale]}</Text>
            <Text color="secondary" size="sm">{stock.exchange === "KRX" ? (ko ? "국내 대표 · 원화" : "Korea · KRW")
              : `${ko ? "미국" : "US"} · ${stock.ticker}`}</Text>
          </VStack>
        </SelectableCard>
      ))}
      {manual && <SelectableCard value="other" label={other} padding={3} className="flex-1 basis-32">
        <VStack gap={1}><Text weight="semibold">{other}</Text><Text size="sm" color="secondary">{ko ? "직접 입력" : "Enter ticker"}</Text></VStack>
      </SelectableCard>}
    </SelectableCardGroup>
  );
}
