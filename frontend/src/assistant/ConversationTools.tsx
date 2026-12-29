import { BookMarked, Trash2 } from "lucide-react";
import { useState } from "react";

import {
  AlertDialog, AlertDialogCancel, AlertDialogContent, AlertDialogDescription, AlertDialogFooter,
  AlertDialogHeader, AlertDialogTitle, AlertDialogTrigger,
} from "@/components/ui/alert-dialog";
import { Button } from "@/components/ui/button";
import {
  Dialog, DialogContent, DialogDescription, DialogHeader, DialogTitle, DialogTrigger,
} from "@/components/ui/dialog";
import type { Thread } from "./types";

interface ToolProps {
  storeName: string;
  thread: Thread;
  disabled: boolean;
  error: string;
  clear: () => Promise<void>;
  forget: (id: string) => Promise<void>;
}

export function ConversationTools({ storeName, thread, disabled, error, clear, forget }: ToolProps) {
  const [removing, setRemoving] = useState<string>();
  const [clearing, setClearing] = useState(false);
  return <div className="flex shrink-0 items-center">
    <Dialog onOpenChange={() => setRemoving(undefined)}>
      <DialogTrigger asChild>
        <Button size="sm" variant="ghost" aria-label="AI 记忆" title="AI 记忆" className="min-w-11 px-2.5 text-muted-foreground">
          <BookMarked aria-hidden /><span className="hidden sm:inline">记忆</span>
        </Button>
      </DialogTrigger>
      <DialogContent>
        <DialogHeader>
          <DialogTitle>AI 记忆</DialogTitle>
          <DialogDescription>仅用于你在「{storeName}」的对话。清空对话后仍会保留这些记忆。</DialogDescription>
        </DialogHeader>
        {!thread.memories.length && <p className="rounded-xl bg-muted p-5 text-center text-sm text-muted-foreground">还没有已确认的记忆。</p>}
        <ul className="grid min-w-0 gap-3">
          {thread.memories.map(item => <li key={item.id} className="grid min-w-0 gap-1 rounded-lg border p-3 text-sm">
            <p className="whitespace-pre-wrap">{item.text}</p>
            {item.id === removing ? <>
              <p className="text-xs text-muted-foreground">删除后，助手将不再把这条记忆用于后续回答。原聊天记录会保留。</p>
              <div className="flex flex-wrap justify-end gap-2">
                <Button variant="outline" size="sm" onClick={() => setRemoving(undefined)}>取消</Button>
                <Button variant="destructive" size="sm" disabled={disabled} onClick={() => void forget(item.id)}>确认删除记忆</Button>
              </div>
            </> : <Button variant="ghost" size="sm" className="justify-self-end text-destructive" disabled={disabled}
              onClick={() => setRemoving(item.id)}><Trash2 aria-hidden />删除记忆</Button>}
          </li>)}
        </ul>
        {error && <p role="alert" className="text-sm text-destructive">{error}</p>}
      </DialogContent>
    </Dialog>
    <AlertDialog open={clearing} onOpenChange={setClearing}>
      <AlertDialogTrigger asChild>
        <Button size="sm" variant="ghost" aria-label="清空对话" title="清空对话"
          className="min-w-11 px-2.5 text-muted-foreground" disabled={disabled || !thread.messages.length}>
          <Trash2 aria-hidden /><span className="hidden sm:inline">清空对话</span>
        </Button>
      </AlertDialogTrigger>
      <AlertDialogContent>
        <AlertDialogHeader>
          <AlertDialogTitle>清空当前对话？</AlertDialogTitle>
          <AlertDialogDescription className="leading-relaxed">
            所有设备都会清空你在「{storeName}」的聊天、图表、未确认的记忆建议和未执行的草稿，正在生成的回复也会停止。
            已确认的 AI 记忆、已保存的台账和发票记录会保留。清空后无法恢复这段对话。
          </AlertDialogDescription>
        </AlertDialogHeader>
        <AlertDialogFooter>
          <AlertDialogCancel>取消</AlertDialogCancel>
          <Button disabled={disabled} variant="destructive" onClick={() => {
            setClearing(false);
            void clear();
          }}>确认清空</Button>
        </AlertDialogFooter>
      </AlertDialogContent>
    </AlertDialog>
  </div>;
}
