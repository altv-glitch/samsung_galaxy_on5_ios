/* Minimal 32-bit ARM runtime helpers the kernel needs (no libgcc/compiler-rt in kernel build).
 * Plain shift/subtract algorithms; written so the compiler cannot turn them into calls to themselves. */
typedef unsigned long long u64;
typedef long long s64;
typedef unsigned int u32;

static u64 udivmod(u64 n, u64 d, u64 *rem)
{
	u64 q = 0, r = 0;
	int i;
	if (d == 0) { if (rem) *rem = n; return ~0ULL; }
	for (i = 63; i >= 0; i--) {
		r = (r << 1) | ((n >> i) & 1);
		if (r >= d) { r -= d; q |= 1ULL << i; }
	}
	if (rem) *rem = r;
	return q;
}
u64 __udivdi3(u64 n, u64 d) { return udivmod(n, d, 0); }
u64 __umoddi3(u64 n, u64 d) { u64 r; udivmod(n, d, &r); return r; }
s64 __divdi3(s64 n, s64 d)
{
	int neg = (n < 0) ^ (d < 0);
	u64 q = udivmod(n < 0 ? -(u64)n : (u64)n, d < 0 ? -(u64)d : (u64)d, 0);
	return neg ? -(s64)q : (s64)q;
}
s64 __moddi3(s64 n, s64 d)
{
	u64 r;
	udivmod(n < 0 ? -(u64)n : (u64)n, d < 0 ? -(u64)d : (u64)d, &r);
	return n < 0 ? -(s64)r : (s64)r;
}
/* double <-> 64-bit int (IEEE754 binary64, softfp-free: uses hardware VFP for the double ops themselves) */
double __floatundidf(u64 v)
{
	double hi = (double)(u32)(v >> 32);
	double lo = (double)(u32)v;
	return hi * 4294967296.0 + lo;
}
double __floatdidf(s64 v)
{
	return v < 0 ? -__floatundidf(-(u64)v) : __floatundidf((u64)v);
}
u64 __fixunsdfdi(double d)
{
	if (d <= 0.0) return 0;
	if (d >= 18446744073709551616.0) return ~0ULL;
	u32 hi = (u32)(d / 4294967296.0);
	double rem = d - (double)hi * 4294967296.0;
	return ((u64)hi << 32) | (u32)rem;
}
int __cxa_atexit(void (*f)(void *), void *a, void *d) { (void)f; (void)a; (void)d; return 0; }
