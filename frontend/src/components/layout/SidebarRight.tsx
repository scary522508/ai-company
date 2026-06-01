import ProcessLog from '../log/ProcessLog';

interface LogEntry {
  agent_id?: string;
  task_id?: string;
  level: string;
  message: string;
  timestamp: string;
}

interface SidebarRightProps {
  logs: LogEntry[];
  onClearLogs: () => void;
}

export default function SidebarRight({ logs, onClearLogs }: SidebarRightProps) {
  return <ProcessLog logs={logs} onClear={onClearLogs} />;
}
