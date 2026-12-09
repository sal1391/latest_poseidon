import type { ComponentType } from "react";
import type { MessagePart } from "../../lib/message-parts";
import { ArtifactPart } from "./ArtifactPart";
import { ChipsPart } from "./ChipsPart";
import { ErrorPart } from "./ErrorPart";
import { FallbackPart } from "./FallbackPart";
import { MetricGridPart } from "./MetricGridPart";
import { PhaseSectionPart } from "./PhaseSectionPart";
import { ReportPart } from "../report/ReportPart";
import { ProofPart } from "./ProofPart";
import { TablePart } from "./TablePart";
import { TextPart } from "./TextPart";
import { ToolEventPart } from "./ToolEventPart";

// Payload interfaces copied from frontend/src/api/types.ts (the Vite app's
// wire types) -- ported, not imported: the two apps are on different React
// majors, but the wire shapes are identical since both talk to the same
// backend.
export interface TextPayload {
  markdown: string;
}
export interface ChipOption {
  id: string;
  label: string;
  send_text?: string;
}
export interface ChipsPayload {
  options: ChipOption[];
  disabled?: boolean;
}
export interface ToolEventPayload {
  tool_seq: number;
  tool: string;
  server: string | null;
  status: "start" | "done" | "error";
  label: string;
}
export interface ErrorPayload {
  code: string;
  message: string;
  hint?: string;
}
export interface TablePayload {
  columns: string[];
  rows: (string | number)[][];
  /** One entry per column; "percent" means a 0-1 fraction. Optional and additive. */
  formats?: ("percent" | "integer" | "points" | null)[];
  /** One entry per row; used where the column entry is null or absent. "points" is a 0-1 fraction difference. */
  row_formats?: ("percent" | "integer" | "points" | null)[];
  title?: string;
}
export interface ProofPayload {
  lines: string[];
}
export interface PhaseSectionPayload {
  title: string;
  markdown: string;
}
export interface MetricGridPeriod {
  start: string;
  end: string;
}
export interface MetricGridMetric {
  name: string;
  friendly: string;
  a: number | null;
  b: number | null;
  unit: string | null;
}
export interface MetricGridPayload {
  periods: { a: MetricGridPeriod; b: MetricGridPeriod };
  metrics: MetricGridMetric[];
}
export interface ArtifactPayload {
  name: string;
  url: string;
  mime: string;
}

export interface PartProps {
  part: MessagePart;
  onChipSelect?: (id: string, sendText: string) => void;
  disabled?: boolean;
}

// The ten registered kinds plus FallbackPart (doc 01 section 4 plus report).
const registry: Record<string, ComponentType<PartProps>> = {
  text: TextPart,
  chips: ChipsPart,
  tool_event: ToolEventPart,
  error: ErrorPart,
  table: TablePart,
  proof: ProofPart,
  metric_grid: MetricGridPart,
  artifact: ArtifactPart,
  phase_section: PhaseSectionPart,
  report: ReportPart,
};

export function PartRenderer(props: PartProps) {
  const Renderer = registry[props.part.kind] ?? FallbackPart;
  return <Renderer {...props} />;
}
