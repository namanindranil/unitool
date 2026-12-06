import {
  Button,
  Callout,
  Checkbox,
  H1,
  H2,
  Pill,
  Row,
  Spacer,
  Stack,
  Stat,
  Text,
  TextArea,
  useCanvasState,
  useHostTheme,
} from "cursor/canvas";

type Ticket = {
  ticketId: string;
  title: string;
  priority: string;
  status: string;
  assigned: string;
};

type Brief = {
  queue: string;
  folder: string;
  fetchedAt: string;
  total: number;
  summary: { high: number; medium: number; low: number; unknown: number };
  tickets: Ticket[];
};

/** Agent replaces this object after each ops-brief run (from .ops-brief-latest.json). */
const BRIEF: Brief = {
  queue: "Tech - OMS",
  folder: "OMS",
  fetchedAt: "",
  total: 0,
  summary: { high: 0, medium: 0, low: 0, unknown: 0 },
  tickets: [],
};

function priorityTone(p: string): "danger" | "warning" | "info" | "neutral" {
  if (p === "HIGH") return "danger";
  if (p === "MEDIUM") return "warning";
  if (p === "LOW") return "info";
  return "neutral";
}

function truncate(s: string, n: number): string {
  return s.length > 72 ? s.slice(0, 69) + "…" : s;
}

export default function OpsBriefPicker() {
  const theme = useHostTheme();
  const [selected, setSelected] = useCanvasState<Record<string, boolean>>("selected", {});
  const [filter, setFilter] = useCanvasState<string>("filter", "ALL");

  const tickets = BRIEF.tickets.filter(
    (t) => filter === "ALL" || t.priority === filter
  );

  const selectedIds = Object.keys(selected).filter((id) => selected[id]);

  function toggle(id: string, checked: boolean) {
    setSelected((prev) => ({ ...prev, [id]: checked }));
  }

  function selectHigh() {
    const next: Record<string, boolean> = { ...selected };
    BRIEF.tickets.forEach((t) => {
      if (t.priority === "HIGH") next[t.ticketId] = true;
    });
    setSelected(next);
  }

  function clearAll() {
    setSelected({});
  }

  function buildLaunchCmd(): string {
    const ids = BRIEF.tickets.filter((t) => selected[t.ticketId]).map((t) => t.ticketId);
    if (!ids.length) return "";
    return `ops-brief launch ${BRIEF.folder || BRIEF.queue} ${ids.join(" ")}`;
  }

  const cmd = buildLaunchCmd();

  if (!BRIEF.tickets.length) {
    return (
      <Stack gap={12}>
        <H1>Ops brief picker</H1>
        <Callout tone="info">
          Run <Text as="span">ops-brief WMS</Text> or <Text as="span">ops-brief OMS</Text> in chat to load tickets here.
        </Callout>
      </Stack>
    );
  }

  return (
    <Stack gap={16}>
      <Stack gap={4}>
        <H1>Ops brief — {BRIEF.queue}</H1>
        <Text tone="secondary" size="small">
          Pending · {BRIEF.total} tickets · fetched {BRIEF.fetchedAt}
        </Text>
      </Stack>

      <Row gap={12} wrap>
        <Stat label="High" value={String(BRIEF.summary.high)} tone="danger" />
        <Stat label="Medium" value={String(BRIEF.summary.medium)} tone="warning" />
        <Stat label="Low" value={String(BRIEF.summary.low)} tone="info" />
      </Row>

      <Callout tone="info">
        Same data as the chat brief. Select tickets below, then copy the launch command into Cursor chat.
      </Callout>

      <Row gap={8} wrap align="center">
        <Button variant="secondary" onClick={selectHigh}>Select all HIGH</Button>
        <Button variant="secondary" onClick={clearAll}>Clear</Button>
        <Spacer />
        {(["ALL", "HIGH", "MEDIUM", "LOW"] as const).map((f) => (
          <Pill
            key={f}
            active={filter === f}
            tone="info"
            onClick={() => setFilter(f)}
          >
            {f}
          </Pill>
        ))}
      </Row>

      <Stack gap={0} style={{ border: `1px solid ${theme.stroke.secondary}`, borderRadius: 8, overflow: "hidden" }}>
        {tickets.map((t) => (
          <Row
            key={t.ticketId}
            gap={12}
            align="start"
            style={{
              padding: "10px 12px",
              borderBottom: `1px solid ${theme.stroke.secondary}`,
              background: theme.bg.elevated,
            }}
          >
            <Checkbox
              checked={!!selected[t.ticketId]}
              onChange={(v) => toggle(t.ticketId, v)}
            />
            <Pill tone={priorityTone(t.priority)} size="sm">{t.priority}</Pill>
            <Stack gap={2} style={{ flex: 1, minWidth: 0 }}>
              <Text weight="semibold">{t.ticketId}</Text>
              <Text size="small">{truncate(t.title, 72)}</Text>
              <Text tone="secondary" size="small">
                {t.status}{t.assigned ? ` · ${t.assigned}` : ""}
              </Text>
            </Stack>
          </Row>
        ))}
      </Stack>

      <Stack gap={8}>
        <H2>Launch in Cursor</H2>
        <TextArea value={cmd} onChange={() => undefined} rows={3} placeholder="Select tickets above…" />
        <Text tone="secondary" size="small">
          {selectedIds.length ? `${selectedIds.length} selected — copy and paste into chat` : "None selected"}
        </Text>
      </Stack>
    </Stack>
  );
}
