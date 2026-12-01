export interface DashboardStats {
  totalUsers: number;
  activeDocuments: number;
  storageUsed: string;
  activeSessions: number;
  usersGrowth: number;
  documentsGrowth: number;
  storageGrowth: number;
  sessionsGrowth: number;
}

export interface ChartDataPoint {
  label: string;
  value: number;
}

export interface AnalyticsReport {
  usersByRole: ChartDataPoint[];
  storageUsage: ChartDataPoint[];
  topAuditActions: ChartDataPoint[];
  activeUsers: ChartDataPoint[];
  topFileTypes: ChartDataPoint[];
  peakHours: ChartDataPoint[];
}
