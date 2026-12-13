import { HttpClient, HttpErrorResponse, HttpInterceptorFn } from '@angular/common/http';
import { Injectable, computed, inject, signal } from '@angular/core';
import { CanActivateFn, Router } from '@angular/router';
import { catchError, firstValueFrom, of, tap, throwError } from 'rxjs';

export interface User {
  id: string; email: string; name: string; role: 'student' | 'admin'; keep_cv: boolean; created_at: string;
  linkedin?: boolean; has_photo?: boolean;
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

  /** Ask the server who is logged in (called once at start-up). */
  load(): Promise<User | null> {
    return firstValueFrom(this.http.get<User>('/api/me').pipe(
      tap(user => this.user.set(user)),
      catchError(() => { this.user.set(null); return of(null); })));
  }

  login(email: string, password: string) {
    return this.http.post<User>('/api/auth/login', { email, password }).pipe(tap(u => this.user.set(u)));
  }

  register(email: string, password: string, name: string, keepCv: boolean) {
    return this.http.post<User>('/api/auth/register', { email, password, name, keep_cv: keepCv })
      .pipe(tap(u => this.user.set(u)));
  }

  logout() {
    return this.http.post('/api/auth/logout', {}).pipe(tap(() => this.user.set(null)));
  }

  deleteAccount() {
    return this.http.delete('/api/me').pipe(tap(() => this.user.set(null)));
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
