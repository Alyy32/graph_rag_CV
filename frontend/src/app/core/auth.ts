import { HttpClient, HttpErrorResponse, HttpInterceptorFn } from '@angular/common/http';
import { Injectable, computed, inject, signal } from '@angular/core';
import { CanActivateFn, Router } from '@angular/router';
import { catchError, firstValueFrom, of, tap, throwError } from 'rxjs';

export interface User {
  id: string; email: string; name: string; role: 'student' | 'admin'; keep_cv: boolean; created_at: string;
  has_password?: boolean; google?: boolean; has_photo?: boolean;
}

/**
 * The logged-in account. The session itself is an HttpOnly cookie the page
 * cannot read: the browser sends it, the server checks it.
 */
@Injectable({ providedIn: 'root' })
export class Auth {
  private http = inject(HttpClient);
  readonly user = signal<User | null>(null);
  readonly isAdmin = computed(() => this.user()?.role === 'admin');
  /** The profile photo (a small JPEG data URL), '' without one: the rail's avatar and Mon compte show it. */
  readonly photo = signal('');

  private loadPhoto(user: User | null) {
    this.photo.set('');
    if (user?.has_photo) {
      this.http.get<{ photo: string }>('/api/me/photo').subscribe({ next: r => this.photo.set(r.photo), error: () => {} });
    }
  }

  /** Ask the server who is logged in (called once at start-up). */
  load(): Promise<User | null> {
    return firstValueFrom(this.http.get<User>('/api/me').pipe(
      tap(user => { this.user.set(user); this.loadPhoto(user); }),
      catchError(() => { this.user.set(null); return of(null); })));
  }

  login(email: string, password: string) {
    return this.http.post<User>('/api/auth/login', { email, password }).pipe(tap(u => { this.user.set(u); this.loadPhoto(u); }));
  }

  register(email: string, password: string, name: string, keepCv: boolean) {
    return this.http.post<User>('/api/auth/register', { email, password, name, keep_cv: keepCv })
      .pipe(tap(u => this.user.set(u)));
  }

  logout() {
    return this.http.post('/api/auth/logout', {}).pipe(tap(() => { this.user.set(null); this.photo.set(''); }));
  }

  deleteAccount() {
    return this.http.delete('/api/me').pipe(tap(() => { this.user.set(null); this.photo.set(''); }));
  }

  // ---------------------------------------------------------------- Mon compte
  rename(name: string) {
    return this.http.patch<User>('/api/me', { name }).pipe(tap(u => this.user.set(u)));
  }
  changePassword(current: string, next: string) {
    return this.http.post<{ ok: boolean }>('/api/me/password', { current, new: next }).pipe(tap(() => {
      const u = this.user();
      if (u) this.user.set({ ...u, has_password: true });
    }));
  }
  setPhoto(file: File, everywhere = false) {
    const form = new FormData();
    form.append('file', file);
    form.append('everywhere', String(everywhere));
    return this.http.put<{ photo: string; resumes_updated: number }>('/api/me/photo', form).pipe(tap(r => {
      this.photo.set(r.photo);
      const u = this.user();
      if (u) this.user.set({ ...u, has_photo: true });
    }));
  }
  photoEverywhere() { return this.http.post<{ resumes_updated: number }>('/api/me/photo/everywhere', {}); }
  removePhoto() {
    return this.http.delete<{ resumes_updated: number }>('/api/me/photo').pipe(tap(() => {
      this.photo.set('');
      const u = this.user();
      if (u) this.user.set({ ...u, has_photo: false });
    }));
  }
}

/** Pages of the platform need an account. */
export const authGuard: CanActivateFn = (_route, state) => {
  const auth = inject(Auth);
  return auth.user() ? true : inject(Router).createUrlTree(['/connexion'], { queryParams: { suite: state.url } });
};

export const adminGuard: CanActivateFn = () => {
  const auth = inject(Auth);
  return auth.isAdmin() ? true : inject(Router).createUrlTree(['/profil']);
};

/** Logged-in people have nothing to do on the login page. */
export const guestGuard: CanActivateFn = () =>
  inject(Auth).user() ? inject(Router).createUrlTree(['/profil']) : true;

/** A session that expired mid-way sends the student back to the login page. */
export const sessionInterceptor: HttpInterceptorFn = (request, next) => {
  const auth = inject(Auth);
  const router = inject(Router);
  return next(request).pipe(catchError((error: unknown) => {
    if (error instanceof HttpErrorResponse && error.status === 401
        && !request.url.includes('/api/auth/') && !request.url.endsWith('/api/me') && auth.user()) {
      auth.user.set(null);
      router.navigate(['/connexion'], { queryParams: { suite: router.url } });
    }
    return throwError(() => error);
  }));
};
