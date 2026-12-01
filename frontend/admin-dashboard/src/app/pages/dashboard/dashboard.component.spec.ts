import { ComponentFixture, TestBed, fakeAsync, tick } from '@angular/core/testing';
import { HttpClientTestingModule, HttpTestingController } from '@angular/common/http/testing';
import { NoopAnimationsModule } from '@angular/platform-browser/animations';
import { DashboardComponent } from './dashboard.component';

describe('DashboardComponent', () => {
  const summaryUrl = '/api/v1/admin/metrics/summary';
  const summary = { users: { total: 142, active: 12, by_role: { admin: 2, viewer: 140 } } };
  let component: DashboardComponent;
  let fixture: ComponentFixture<DashboardComponent>;
  let http: HttpTestingController;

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
    http = TestBed.inject(HttpTestingController);
  });

  afterEach(() => http.verify());

  it('should create', () => {
    expect(component).toBeTruthy();
  });

  it('should start with loading state', () => {
    expect(component.loading).toBeTrue();
    expect(component.stats).toBeNull();
  });

  it('should load dashboard stats', fakeAsync(() => {
    fixture.detectChanges();
    flushSummary(summary);
    tick(700);
    fixture.detectChanges();
    expect(component.loading).toBeFalse();
    expect(component.stats).toBeTruthy();
    expect(component.stats!.totalUsers).toBeGreaterThan(0);
  }));

  it('should display stat cards when loaded', fakeAsync(() => {
    fixture.detectChanges();
    flushSummary(summary);
    tick(700);
    fixture.detectChanges();
    const compiled = fixture.nativeElement as HTMLElement;
    const statCards = compiled.querySelectorAll('.stat-card');
    expect(statCards.length).toBe(4);
  }));

  it('should replace the spinner with a retryable error and show stats after retry', fakeAsync(() => {
    const compiled = fixture.nativeElement as HTMLElement;
    fixture.detectChanges();
    expect(compiled.querySelector('mat-spinner')).not.toBeNull();

    for (const request of http.match({ method: 'GET', url: summaryUrl })) {
      request.flush({}, { status: 500, statusText: 'Internal Server Error' });
    }
    fixture.detectChanges();
    expect(compiled.querySelector('mat-spinner')).toBeNull();
    expect(compiled.querySelector('[role="alert"]')?.textContent).toContain('Failed to load dashboard stats');
    expect(compiled.querySelector('.stat-card')).toBeNull();
    const retry = compiled.querySelector('button');
    expect(retry?.textContent?.trim()).toBe('Retry');

    retry?.click();
    fixture.detectChanges();
    expect(compiled.querySelector('mat-spinner')).not.toBeNull();
    expect(compiled.querySelector('[role="alert"]')).toBeNull();

    flushSummary(summary);
    tick();
    fixture.detectChanges();
    expect(compiled.querySelector('mat-spinner')).toBeNull();
    expect(compiled.querySelector('[role="alert"]')).toBeNull();
    expect(compiled.querySelectorAll('.stat-card').length).toBe(4);
    expect(compiled.querySelector('.stat-value')?.textContent).toBe('142');
    expect(component.signupChartData.labels).toEqual(['admin', 'viewer']);
  }));

  it('should show zeroed stats without an error when the summary is empty', fakeAsync(() => {
    fixture.detectChanges();
    flushSummary({});
    tick();
    fixture.detectChanges();

    const compiled = fixture.nativeElement as HTMLElement;
    expect(compiled.querySelector('mat-spinner')).toBeNull();
    expect(compiled.querySelector('[role="alert"]')).toBeNull();
    expect(Array.from(compiled.querySelectorAll('.stat-value'), value => value.textContent))
      .toEqual(['0', '0', '0 B', '0']);
  }));

  it('should cancel the pending chart request when retrying a failed stats request', fakeAsync(() => {
    fixture.detectChanges();
    const [statsRequest, chartRequest] = http.match({ method: 'GET', url: summaryUrl });
    statsRequest.flush({}, { status: 500, statusText: 'Internal Server Error' });
    fixture.detectChanges();

    const compiled = fixture.nativeElement as HTMLElement;
    compiled.querySelector('button')!.click();
    flushSummary(summary);
    tick();
    fixture.detectChanges();

    expect(chartRequest.cancelled).toBeTrue();
    expect(component.signupChartData.labels).toEqual(['admin', 'viewer']);
  }));

  it('should show page title', fakeAsync(() => {
    fixture.detectChanges();
    flushSummary(summary);
    tick(700);
    fixture.detectChanges();
    const compiled = fixture.nativeElement as HTMLElement;
    expect(compiled.textContent).toContain('Dashboard');
  }));

  function flushSummary(response: object): void {
    for (const request of http.match({ method: 'GET', url: summaryUrl })) {
      request.flush(response);
    }
  }
});
