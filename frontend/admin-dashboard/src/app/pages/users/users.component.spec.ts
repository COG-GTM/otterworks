import { ComponentFixture, TestBed, fakeAsync, flush, tick } from '@angular/core/testing';
import { HttpClientTestingModule, HttpTestingController, TestRequest } from '@angular/common/http/testing';
import { MatSnackBar } from '@angular/material/snack-bar';
import { RouterTestingModule } from '@angular/router/testing';
import { NoopAnimationsModule } from '@angular/platform-browser/animations';
import { UsersComponent } from './users.component';

describe('UsersComponent', () => {
  let component: UsersComponent;
  let fixture: ComponentFixture<UsersComponent>;
  let http: HttpTestingController;

  function expectUsersRequest(): TestRequest {
    return http.expectOne(request => request.url === '/api/v1/admin/users' && request.method === 'GET');
  }

  function showPage(page: number, total = 41, displayName = 'Alice Example', perPage = 20, status = 'active'): void {
    expectUsersRequest().flush({
      users: [{ id: `user-${page}`, display_name: displayName, email: 'alice@example.com', role: 'editor', status }],
      total,
      page,
      per_page: perPage,
    });
    fixture.detectChanges();
  }

  function nextPage(): void {
    const nextButton: HTMLButtonElement = fixture.nativeElement.querySelector('.mat-mdc-paginator-navigation-next');
    expect(nextButton.disabled).toBeFalse();
    nextButton.click();
  }

  function enterSearch(value: string): void {
    const input: HTMLInputElement = fixture.nativeElement.querySelector('input');
    input.value = value;
    input.dispatchEvent(new Event('input'));
  }

  beforeEach(async () => {
    await TestBed.configureTestingModule({
      imports: [
        UsersComponent,
        HttpClientTestingModule,
        RouterTestingModule,
        NoopAnimationsModule,
      ],
    }).compileComponents();

    fixture = TestBed.createComponent(UsersComponent);
    component = fixture.componentInstance;
    http = TestBed.inject(HttpTestingController);
  });

  afterEach(() => http.verify());

  it('should create', () => {
    expect(component).toBeTruthy();
  });

  it('should start with loading state', () => {
    expect(component.loading).toBeTrue();
  });

  it('should load users', () => {
    fixture.detectChanges();
    showPage(1);
    expect(component.loading).toBeFalse();
    expect(component.dataSource.data.length).toBeGreaterThan(0);
  });

  it('should have correct displayed columns', () => {
    expect(component.displayedColumns).toEqual([
      'displayName', 'role', 'status', 'department', 'lastLogin', 'actions',
    ]);
  });

  it('should request page two and render its rows and the server total', () => {
    fixture.detectChanges();
    showPage(1);
    const paginator: HTMLElement = fixture.nativeElement.querySelector('mat-paginator');
    const nextButton = paginator.querySelector<HTMLButtonElement>('.mat-mdc-paginator-navigation-next')!;
    const sortHeader: HTMLElement = fixture.nativeElement.querySelector('.mat-sort-header');
    sortHeader.click();
    fixture.detectChanges();
    expect(fixture.nativeElement.textContent).toContain('1 – 20 of 41');
    nextButton.focus();
    nextPage();

    const request = expectUsersRequest();
    expect(request.request.params.get('page')).toBe('2');
    expect(request.request.params.get('per_page')).toBe('20');
    fixture.detectChanges();
    expect(fixture.nativeElement.querySelector('mat-paginator')).toBe(paginator);
    expect(document.activeElement).toBe(nextButton);
    expect(sortHeader.getAttribute('aria-sort')).toBe('ascending');
    expect(fixture.nativeElement.textContent).toContain('1 – 20 of 41');
    expect(fixture.nativeElement.querySelector('mat-progress-bar')).not.toBeNull();

    request.flush({
      users: [{ id: 'user-21', display_name: 'Second Page User', email: 'page2@example.com' }],
      total: 41,
      page: 2,
      per_page: 20,
    });
    fixture.detectChanges();
    expect(fixture.nativeElement.textContent).toContain('Second Page User');
    expect(fixture.nativeElement.textContent).not.toContain('Alice Example');
    expect(fixture.nativeElement.textContent).toContain('21 – 40 of 41');
    expect(fixture.nativeElement.querySelector('mat-paginator')).toBe(paginator);
    expect(fixture.nativeElement.querySelector('.mat-sort-header')).toBe(sortHeader);
    expect(sortHeader.getAttribute('aria-sort')).toBe('ascending');
    expect(document.activeElement).toBe(nextButton);
    expect(fixture.nativeElement.querySelector('mat-progress-bar')).toBeNull();
  });

  it('should apply text filter by resetting to page one and sending all active filters', fakeAsync(() => {
    fixture.detectChanges();
    showPage(2, 41, 'Second Page User', 10);
    expect(fixture.nativeElement.textContent).toContain('11 – 20 of 41');
    component.roleFilter = 'editor';
    component.statusFilter = 'active';
    enterSearch('Al');
    tick(150);
    enterSearch(' Alice ');
    tick(299);
    http.expectNone(request => request.url === '/api/v1/admin/users');
    tick(1);

    const request = expectUsersRequest();
    expect(request.request.params.get('page')).toBe('1');
    expect(request.request.params.get('per_page')).toBe('10');
    expect(request.request.params.get('q')).toBe('Alice');
    expect(request.request.params.get('role')).toBe('editor');
    expect(request.request.params.get('status')).toBe('active');
    request.flush({
      users: [{ id: 'user-1', display_name: 'Alice Editor', email: 'alice@example.com' }],
      total: 21,
      page: 1,
      per_page: 10,
    });
    fixture.detectChanges();
    expect(fixture.nativeElement.textContent).toContain('1 – 10 of 21');
    enterSearch('Alice');
    tick(300);
    http.expectNone(request => request.url === '/api/v1/admin/users');
    nextPage();
    const nextRequest = expectUsersRequest();
    expect(nextRequest.request.params.get('page')).toBe('2');
    expect(nextRequest.request.params.get('q')).toBe('Alice');
    expect(nextRequest.request.params.get('role')).toBe('editor');
    expect(nextRequest.request.params.get('status')).toBe('active');
    nextRequest.flush({ users: [], total: 21, page: 2, per_page: 10 });
    flush();
  }));

  it('should clear stale results and retry the same query when a filter request fails', fakeAsync(() => {
    const snackBar = fixture.debugElement.injector.get(MatSnackBar);
    const open = spyOn(snackBar, 'open').and.callThrough();
    fixture.detectChanges();
    showPage(2, 41, 'Second Page User');

    enterSearch('Bob');
    tick(300);
    const failed = expectUsersRequest();
    failed.flush(null, { status: 500, statusText: 'Server Error' });
    fixture.detectChanges();

    expect(fixture.nativeElement.textContent).not.toContain('Second Page User');
    expect(fixture.nativeElement.textContent).toContain('0 of 0');
    expect(open).toHaveBeenCalledWith('Could not load users', 'Retry');

    open.calls.mostRecent().returnValue.dismissWithAction();
    const retry = expectUsersRequest();
    expect(retry.request.params.toString()).toBe(failed.request.params.toString());
    retry.flush({ users: [{ id: 'bob-1', display_name: 'Bob Example' }], total: 1, page: 1, per_page: 20 });
    fixture.detectChanges();
    expect(fixture.nativeElement.textContent).toContain('Bob Example');
    flush();
  }));

  it('should cancel an in-flight page request when the search changes', fakeAsync(() => {
    fixture.detectChanges();
    showPage(1);
    nextPage();
    const pageTwo = expectUsersRequest();
    fixture.detectChanges();

    enterSearch('Alice');
    tick(300);

    expect(pageTwo.cancelled).toBeTrue();
    showPage(1, 1);
    expect(fixture.nativeElement.textContent).toContain('1 – 1 of 1');
    flush();
  }));

  it('should refresh the pending filtered page when a user action succeeds', fakeAsync(() => {
    const open = spyOn(fixture.debugElement.injector.get(MatSnackBar), 'open');
    fixture.detectChanges();
    showPage(2, 41, 'Second Page User', 10, 'suspended');
    component.restoreUser(component.dataSource.data[0]);
    const restore = http.expectOne({
      method: 'PUT',
      url: '/api/v1/admin/users/user-2/activate',
    });

    component.roleFilter = 'editor';
    component.statusFilter = 'active';
    enterSearch('Alice');
    tick(300);
    const filter = expectUsersRequest();
    expect(filter.request.params.get('page')).toBe('1');

    restore.flush({ id: 'user-2', status: 'active' });
    const refresh = expectUsersRequest();
    expect(filter.cancelled).toBeTrue();
    expect(refresh.request.params.get('page')).toBe('1');
    expect(refresh.request.params.get('per_page')).toBe('10');
    expect(refresh.request.params.get('q')).toBe('Alice');
    expect(refresh.request.params.get('role')).toBe('editor');
    expect(refresh.request.params.get('status')).toBe('active');
    refresh.flush({ users: [], total: 0, page: 1, per_page: 10 });
    expect(open).toHaveBeenCalledWith('Second Page User has been restored', 'Dismiss', { duration: 3000 });
    flush();
  }));

  it('should load the last valid page when the current page no longer exists', () => {
    fixture.detectChanges();
    showPage(2, 21);
    component.loadUsers();
    const refresh = expectUsersRequest();
    expect(refresh.request.params.get('page')).toBe('2');
    refresh.flush({ users: [], total: 20, page: 2, per_page: 20 });

    const previous = expectUsersRequest();
    expect(previous.request.params.get('page')).toBe('1');
    previous.flush({ users: [], total: 20, page: 1, per_page: 20 });
    fixture.detectChanges();
    expect(fixture.nativeElement.textContent).toContain('1 – 20 of 20');
  });

  it('should display page title', () => {
    fixture.detectChanges();
    showPage(1);
    const compiled = fixture.nativeElement as HTMLElement;
    expect(compiled.textContent).toContain('User Management');
  });
});
