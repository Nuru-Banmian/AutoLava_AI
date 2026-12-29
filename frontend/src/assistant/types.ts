import type { components } from "@/api/generated";

type Schema = components["schemas"];
export type Evidence = Schema["AssistantEvidence"];
export type Block = Schema["AssistantBlock"];
export type Field = Schema["AssistantField"];
export type Card = Schema["AssistantCard"];
export type Message = Schema["AssistantMessage"];
export type Thread = Schema["AssistantThreadView"];
export type CardCommand = Schema["CardCommand"]["command"];
export type UpdateCard = (card: Card, command: CardCommand, fields?: Record<string, string>) => Promise<void>;
export type Question = Omit<Schema["SendMessage"], "epoch">;
