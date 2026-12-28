import { ChartNoAxesCombined, List } from "lucide-react";
import { Button } from "@/components/ui/button";

export function RecordViewSwitch({ analysis, onSwitch }: { analysis: boolean; onSwitch(): void }) {
  return <div role="group" aria-label="营业记录视图" className="grid w-full max-w-md grid-cols-2 gap-1 rounded-xl border border-border bg-white p-1">
    <Button type="button" variant={analysis ? "outline" : "default"} aria-pressed={!analysis} onClick={analysis ? onSwitch : undefined}>
      <List aria-hidden="true" />记录
    </Button>
    <Button type="button" variant={analysis ? "default" : "outline"} aria-pressed={analysis} onClick={analysis ? undefined : onSwitch}>
      <ChartNoAxesCombined aria-hidden="true" />经营分析
    </Button>
  </div>;
}
