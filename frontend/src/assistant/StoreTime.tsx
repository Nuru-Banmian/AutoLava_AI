export function StoreTime({ time, timezone }: { time: string; timezone: string }) {
  const date = new Date(time);
  if (!Number.isFinite(date.valueOf())) return null;
  return <time dateTime={time} title={timezone}>{new Intl.DateTimeFormat("zh-CN", {
    timeZone: timezone, year: "numeric", month: "2-digit", day: "2-digit",
    hour: "2-digit", minute: "2-digit", hourCycle: "h23",
  }).format(date)}</time>;
}
