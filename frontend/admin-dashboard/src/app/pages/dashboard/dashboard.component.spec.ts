import { ComponentFixture, TestBed, fakeAsync, tick } from '@angular/core/testing';
import { HttpClientTestingModule, HttpTestingController } from '@angular/common/http/testing';
import { NoopAnimationsModule } from '@angular/platform-browser/animations';
import { DashboardComponent } from './dashboard.component';

describe('DashboardComponent', () => {
  let component: DashboardComponent;
  let fixture: ComponentFixture<DashboardComponent>;

  beforeEach(async () => {
    await TestBed.configureTestingModule({
      imports: [
        DashboardComponent,
        HttpClientTestingModule,
        NoopAnimationsModule,
      ],
    }).compileComponents();

    fixture = TestBed.createComponent(DashboardComponent);
    component = fixture.componentInstance;
  });

  it('should create', () => {
    expect(component).toBeTruthy();
  });

  it('should start with loading state', () => {
    expect(component.loading).toBeTrue();
    expect(component.stats).toBeNull();
  });

  it('should load dashboard stats', fakeAsync(() => {
    fixture.detectChanges();
    tick(700);
    fixture.detectChanges();
    expect(component.loading).toBeFalse();
    expect(component.stats).toBeTruthy();
    expect(component.stats!.totalUsers).toBeGreaterThan(0);
  }));

  it('should display stat cards when loaded', fakeAsync(() => {
    fixture.detectChanges();
    tick(700);
    fixture.detectChanges();
    const compiled = fixture.nativeElement as HTMLElement;
    const statCards = compiled.querySelectorAll('.stat-card');
    expect(statCards.length).toBe(4);
  }));

  it('should show page title', fakeAsync(() => {
    fixture.detectChanges();
    tick(700);
    fixture.detectChanges();
    const compiled = fixture.nativeElement as HTMLElement;
    expect(compiled.textContent).toContain('Dashboard');
  }));

  describe('charts', () => {
    const summaryUrl = '/api/v1/admin/metrics/summary';
    let httpMock: HttpTestingController;

    function render(summary: object): HTMLElement {
      httpMock = TestBed.inject(HttpTestingController);
      fixture.detectChanges();
      httpMock.match(summaryUrl).forEach(req => req.flush(summary));
      fixture.detectChanges();
      return fixture.nativeElement as HTMLElement;
    }

    function cardTitles(el: HTMLElement): string[] {
      return Array.from(el.querySelectorAll('.chart-card mat-card-title')).map(t => t.textContent!.trim());
    }

    it('titles the charts after the data they plot', () => {
      const el = render({
        users: { total: 3, by_role: { admin: 1, super_admin: 2 } },
        audit: { top_actions: { 'user.updated': 4 } },
      });

      expect(cardTitles(el)).toEqual(['Users by role', 'Top audit actions (last 7 days)']);
      expect(component.roleChartData.labels).toEqual(['Super admin', 'Admin']);
      expect(component.auditActionsChartData.labels).toEqual(['user.updated']);
      expect(el.querySelectorAll('.chart-card canvas').length).toBe(2);
    });

    it('waits for chart data before showing the empty state', () => {
      httpMock = TestBed.inject(HttpTestingController);
      fixture.detectChanges();
      const [statsReq, chartsReq] = httpMock.match(summaryUrl);
      statsReq.flush({ users: { total: 0 } });
      fixture.detectChanges();

      const el = fixture.nativeElement as HTMLElement;
      expect(cardTitles(el)).toEqual(['Users by role', 'Top audit actions (last 7 days)']);
      expect(el.querySelectorAll('.chart-empty').length).toBe(0);

      chartsReq.flush({ users: { by_role: {} }, audit: { top_actions: {} } });
      fixture.detectChanges();
      expect(el.querySelectorAll('.chart-empty').length).toBe(2);
    });

    it('shows an empty state instead of a placeholder bar when there is no data', () => {
      const el = render({
        users: { total: 0, by_role: {} },
        audit: { total_events: 40, top_actions: {} },
      });

      expect(el.querySelectorAll('.chart-card canvas').length).toBe(0);
      const empty = Array.from(el.querySelectorAll('.chart-empty')).map(e => e.textContent!.trim());
      expect(empty).toEqual(['No users yet', 'No audit events in the last 7 days']);
    });
  });
});
