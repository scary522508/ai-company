import { type ReactNode } from 'react';
import './AppLayout.css';

interface AppLayoutProps {
  topBar: ReactNode;
  statsBar?: ReactNode;
  sidebarLeft: ReactNode;
  sidebarRight: ReactNode;
  children: ReactNode;
}

export default function AppLayout({ topBar, statsBar, sidebarLeft, sidebarRight, children }: AppLayoutProps) {
  return (
    <div className="app-layout">
      <div className="app-layout-topbar">{topBar}</div>
      {statsBar && <div className="app-layout-statsbar">{statsBar}</div>}
      <div className="app-layout-body">
        <div className="app-layout-sidebar-left">{sidebarLeft}</div>
        <div className="app-layout-main">{children}</div>
        <div className="app-layout-sidebar-right">{sidebarRight}</div>
      </div>
    </div>
  );
}
