"""実車スキャンの点群に、左右対称の滑らかな外板（断面曲線を前後につないだロフト面）を当てはめる。

scan_model.py から使う。座標は車両座標（+X 前、+Y 左、+Z 上）。

外板は、前後方向に並べた断面（ステーション）ごとの半断面曲線（3 次 B スプライン）で表す。
半断面は下面中央 (y=0) から始まり、左側面を上がって上面中央 (y=0) で終わる。右側は鏡像。
制御点を、点群への距離（点と接線の距離）と、断面方向・前後方向の曲げの小ささの釣り合いで
最小二乗に解き、対応付けを取り直して繰り返す（変形する ICP）。撮り漏れの所は曲げの項が
前後・周りの形からなめらかに補う。
"""
import numpy as np
from scipy import sparse
from scipy.interpolate import BSpline
from scipy.sparse.linalg import spsolve
from scipy.spatial import cKDTree

DEGREE = 3


def bspline_basis(n_ctrl, params, deriv=0):
    """一様・端点固定の 3 次 B スプラインの基底行列 (len(params), n_ctrl)。"""
    inner = np.linspace(0, 1, n_ctrl - DEGREE + 1)
    knots = np.concatenate([[0] * DEGREE, inner, [1] * DEGREE])
    eye = np.eye(n_ctrl)
    out = np.zeros((len(params), n_ctrl))
    p = np.clip(params, 0, 1 - 1e-12)
    for k in range(n_ctrl):
        b = BSpline(knots, eye[k], DEGREE)
        out[:, k] = b.derivative(deriv)(p) if deriv else b(p)
    return out


class Skin:
    def __init__(self, xs, n_ctrl=40, samples=400):
        self.xs = np.asarray(xs, float)
        self.K = n_ctrl
        self.t = np.linspace(0, 1, samples)
        self.B = bspline_basis(n_ctrl, self.t)
        self.dB = bspline_basis(n_ctrl, self.t, 1)
        self.P = None  # (N, K, 2) 制御点 (y, z)

    # ------------------------------------------------------------ 初期形
    def init_ellipse(self, half_width, z_bottom, z_top):
        """各ステーションを楕円の右半分（下中央 → 側面 → 上中央）で初期化する。"""
        th = np.linspace(-np.pi / 2, np.pi / 2, self.K)
        zc = (z_bottom + z_top) / 2
        hz = (z_top - z_bottom) / 2
        y = half_width[:, None] * np.cos(th)[None]
        z = zc[:, None] + hz[:, None] * np.sin(th)[None]
        y[:, 0] = y[:, -1] = 0
        self.P = np.stack([y, z], -1)

    def refine(self, n_ctrl, samples=None):
        """今の曲線を、制御点を増やした B スプラインに写し替える（形は変えない）。"""
        dense = np.linspace(0, 1, 600)
        old = bspline_basis(self.K, dense)
        new = bspline_basis(n_ctrl, dense)
        pinv = np.linalg.pinv(new)
        self.P = np.stack([pinv @ (old @ self.P[i]) for i in range(len(self.xs))])
        self.K = n_ctrl
        self.B = bspline_basis(n_ctrl, self.t)
        self.dB = bspline_basis(n_ctrl, self.t, 1)

    # ------------------------------------------------------------ 評価
    def curve(self, i, P=None):
        P = self.P if P is None else P
        return self.B @ P[i], self.dB @ P[i]

    @staticmethod
    def outward(tangent):
        """反時計回り（下中央 → 左側面 → 上中央）の曲線の外向き法線。"""
        n = np.stack([tangent[:, 1], -tangent[:, 0]], -1)
        return n / np.maximum(np.linalg.norm(n, axis=1, keepdims=True), 1e-12)

    # ------------------------------------------------------------ 当てはめ
    def fit(self, station_pts, iters=40, lam_s=(3.0, 0.3), lam_x=(30.0, 4.0), scale=(0.10, 0.03),
            inside_floor=None, layer_gap=0.012, end_stiff=None, log=None):
        """station_pts[i] = (Q (n,2) の (|y|, z), 基本の重み (n,), 内側に深い点を減らすか (n,) bool)。

        lam_s: 断面方向の曲げの重み（始め, 終わり）。lam_x: 前後方向の曲げの重み。
        scale: 点の重みを下げ始める距離（始め, 終わり）[m]。遠い点ほど重みが小さい（Cauchy）。
        """
        N, K = len(self.xs), self.K
        nv = N * K * 2
        # 制御点の 2 階差分は間隔の 2 乗で小さくなるので、制御点数によらず同じ曲げの強さになるよう補正する
        kfac = (K / 12.0) ** 1.5
        # ステーションごとの断面方向の曲げの倍率（端は点が少なく乱れやすいので固くする）
        smul = np.ones(N) if end_stiff is None else np.asarray(end_stiff, float)

        def idx(i, k, c):
            return (i * K + k) * 2 + c

        # 正則化（曲げ）の行列は毎回同じ
        def reg_rows(ls, lx):
            rows, cols, vals = [], [], []
            r = 0
            for i in range(N):
                for k in range(1, K - 1):
                    for c in range(2):
                        for kk, w in ((k - 1, 1), (k, -2), (k + 1, 1)):
                            rows.append(r); cols.append(idx(i, kk, c)); vals.append(w * ls * smul[i])
                        r += 1
            for i in range(1, N - 1):
                for k in range(K):
                    for c in range(2):
                        for ii, w in ((i - 1, 1), (i, -2), (i + 1, 1)):
                            rows.append(r); cols.append(idx(ii, k, c)); vals.append(w * lx)
                        r += 1
            # 拘束: 両端は y=0、端の接線は水平（鏡像とつないだとき角が立たないように）
            big = 200.0
            for i in range(N):
                for (a, c, b, c2) in ((0, 0, None, None), (K - 1, 0, None, None), (0, 1, 1, 1), (K - 1, 1, K - 2, 1)):
                    rows.append(r); cols.append(idx(i, a, c)); vals.append(big)
                    if b is not None:
                        rows.append(r); cols.append(idx(i, b, c2)); vals.append(-big)
                    r += 1
            return sparse.csr_matrix((vals, (rows, cols)), shape=(r, nv))

        for it in range(iters):
            f = it / max(iters - 1, 1)
            ls = lam_s[0] * (lam_s[1] / lam_s[0]) ** f * kfac
            lx = lam_x[0] * (lam_x[1] / lam_x[0]) ** f
            sc = scale[0] * (scale[1] / scale[0]) ** f
            rows, cols, vals, rhs = [], [], [], []
            r = 0
            total_w = 0.0
            res = []
            for i in range(N):
                Q, w0, deep_ok = station_pts[i]
                if len(Q) == 0:
                    continue
                C, dC = self.curve(i)
                nrm = self.outward(dC)
                j = cKDTree(C).query(Q)[1]
                d = ((Q - C[j]) * nrm[j]).sum(1)  # 正 = 曲線の外側
                w = w0 / (1 + (d / sc) ** 2)
                # 二重の層（カウルの裏側・ポッドの内側も写っている）: 曲線のその場所に外側の層の点が
                # 乗っているなら、それより内側の点は裏側の面とみなして重みを下げる
                on = np.abs(d) < 0.008
                support = np.bincount(j[on], minlength=len(C)).astype(float)
                support = np.convolve(support, np.ones(7), "same")
                inner = (d < -layer_gap) & (support[j] >= 4)
                w = np.where(inner, w * 0.03, w)
                if inside_floor is not None:
                    deep = (~deep_ok) & (d < -inside_floor)
                    w = np.where(deep, w * 0.05, w)
                res.append(np.abs(d))
                sw = np.sqrt(w)
                Bj = self.B[j]  # (n, K)
                nz = np.nonzero(Bj > 1e-9)
                pr, pk = nz
                for c in range(2):
                    rows.append(r + pr)
                    cols.append((i * K + pk) * 2 + c)
                    vals.append(sw[pr] * Bj[pr, pk] * nrm[j[pr], c])
                rhs.append(sw * (Q * nrm[j]).sum(1))
                r += len(Q)
                total_w += w.sum()
            A_data = sparse.csr_matrix((np.concatenate(vals), (np.concatenate(rows), np.concatenate(cols))),
                                       shape=(r, nv))
            b_data = np.concatenate(rhs)
            # データ項の大きさを点数で正規化し、正則化との釣り合いを点の密度に依らなくする
            s = np.sqrt(N * K / max(total_w, 1e-9)) * 3.0
            R = reg_rows(ls, lx)
            damp = 0.05
            A = sparse.vstack([A_data * s, R, sparse.identity(nv) * damp]).tocsr()
            b = np.concatenate([b_data * s, np.zeros(R.shape[0]), self.P.ravel() * damp])
            x = spsolve((A.T @ A).tocsc(), A.T @ b)
            self.P = x.reshape(N, K, 2)
            if log and (it % 5 == 0 or it == iters - 1):
                allr = np.concatenate(res)
                log("    当てはめ K=%d %2d/%d: 曲げ %.2f/%.1f  中央値 %.1f mm  90%% %.1f mm" % (
                    K, it + 1, iters, ls, lx, 1000 * np.median(allr), 1000 * np.percentile(allr, 90)))
        return self.P


# ---------------------------------------------------------------- 点群の準備と当てはめの手順

def _ext(keys, vals, fn):
    """keys ごとの最大（fn=np.maximum）/最小（np.minimum）を各点に返す。"""
    u, inv = np.unique(keys, return_inverse=True)
    m = np.full(len(u), -np.inf if fn is np.maximum else np.inf)
    fn.at(m, inv.ravel(), vals)
    return m[inv.ravel()]


def prepare_stations(cowl, chassis, n_stations=150, convex_behind=-0.3, ground=0.035, seed=0):
    """当てはめ用に、ステーションごとの (|y|, z) 点・重み・内側に深くてよいか、を作る。

    cowl, chassis: (n, 6) 点と法線（車両座標）。カウルは外板、シャシーは外周に近い点だけ使う。
    convex_behind: これより後ろは断面が凸なので、各高さの最も外側の点だけ使う（裏側の層を除く）。
    """
    rng = np.random.default_rng(seed)
    # 前後方向を向いた面（端面）は断面に面として写り込むので使わない
    cowl = cowl[np.abs(cowl[:, 3]) < 0.6][:, :3]
    chassis = chassis[np.abs(chassis[:, 3]) < 0.6][:, :3]
    x0 = min(cowl[:, 0].min(), chassis[:, 0].min())
    x1 = max(cowl[:, 0].max(), chassis[:, 0].max())
    xs = np.linspace(x0 + 0.01, x1 - 0.01, n_stations)
    dx = xs[1] - xs[0]

    def slab(P, x):
        return P[np.abs(P[:, 0] - x) < dx * 0.6]

    st, hw, zb, zt, floor = [], [], [], [], []
    for x in xs:
        a, b = slab(cowl, x), slab(chassis, x)
        A = np.c_[np.abs(a[:, 1]), a[:, 2]]
        Bq = np.c_[np.abs(b[:, 1]), b[:, 2]]
        keepB = np.zeros(len(Bq), bool)
        if len(Bq):
            # シャシーの点は、中心から見た角度ごとに外周 2 cm 以内のものだけ（車内の物を除く）
            c = np.array([0.0, 0.22])
            allp = np.r_[A, Bq]
            angA = np.arctan2(allp[:, 1] - c[1], allp[:, 0] - c[0])
            angB = np.arctan2(Bq[:, 1] - c[1], Bq[:, 0] - c[0])
            bins = np.linspace(-np.pi / 2 - 1e-6, np.pi / 2 + 1e-6, 61)
            ia, ib = np.digitize(angA, bins), np.digitize(angB, bins)
            rmax = np.zeros(len(bins) + 1)
            np.maximum.at(rmax, ia, np.hypot(*(allp - c).T))
            keepB = np.hypot(*(Bq - c).T) > rmax[ib] - 0.02
        Q = np.r_[A, Bq[keepB]]
        w = np.r_[np.ones(len(A)), 0.7 * np.ones(keepB.sum())]
        deep_ok = np.r_[np.ones(len(A), bool), np.zeros(keepB.sum(), bool)]
        if x < convex_behind and len(Q):
            zk, yk = np.floor(Q[:, 1] / 0.01).astype(int), np.floor(Q[:, 0] / 0.01).astype(int)
            keep = ((Q[:, 0] >= _ext(zk, Q[:, 0], np.maximum) - 0.012)
                    | (Q[:, 1] >= _ext(yk, Q[:, 1], np.maximum) - 0.012)
                    | (Q[:, 1] <= _ext(yk, Q[:, 1], np.minimum) + 0.012))
            Q, w, deep_ok = Q[keep], w[keep], deep_ok[keep]
        if len(Q) > 4000:
            sel = rng.choice(len(Q), 4000, replace=False)
            Q, w, deep_ok = Q[sel], w[sel], deep_ok[sel]
        st.append([Q, w, deep_ok])
        hw.append(np.percentile(Q[:, 0], 98) if len(Q) else 0.05)
        zt.append(np.percentile(Q[:, 1], 98) if len(Q) else 0.3)
        zb.append(np.percentile(Q[:, 1], 2) if len(Q) else 0.1)
        bc = b[np.abs(b[:, 1]) < 0.15]
        floor.append(np.percentile(bc[:, 2], 3) if len(bc) > 30 else np.nan)

    from scipy.ndimage import minimum_filter1d, uniform_filter1d
    hw = uniform_filter1d(np.array(hw), 9, mode="nearest")
    zt = uniform_filter1d(np.array(zt), 9, mode="nearest")
    zb = uniform_filter1d(np.array(zb), 9, mode="nearest")
    # 床（下面）: シャシー中央付近の低い所。車内の物で高く出る所があるので前後 ±0.3 m の最小を取る
    fl = np.array(floor)
    ok = np.isfinite(fl)
    fl = np.interp(xs, xs[ok], fl[ok])
    fl = minimum_filter1d(fl, int(0.6 / dx) | 1, mode="nearest")
    fl = np.maximum(uniform_filter1d(fl, 9, mode="nearest"), ground)
    for i in range(len(xs)):
        Q, w, dok = st[i]
        yy = np.linspace(0, min(0.22, 0.7 * hw[i]), 15)
        st[i] = (np.r_[Q, np.c_[yy, np.full(15, fl[i])]],
                 np.r_[w, np.full(15, 0.6 * max(len(Q), 1) / 200)],
                 np.r_[dok, np.ones(15, bool)])
    return xs, st, (hw + 0.02, zb - 0.01, zt + 0.02)


def fit_skin(xs, st, init, n_ctrl=40, final=(0.6, 12.0), log=None):
    """粗い曲線（制御点 12）から 24 → n_ctrl と細かくしながら当てはめる（折れ込みを防ぐ）。"""
    sk = Skin(xs, n_ctrl=12)
    sk.init_ellipse(*init)
    # 端は点が少なく乱れやすいので、端から 0.3 m は断面方向の曲げを最大 4 倍に固くする
    end = 1 + 3 * np.clip(1 - np.minimum(xs - xs[0], xs[-1] - xs) / 0.3, 0, 1)
    kw = dict(inside_floor=0.015, end_stiff=end, log=log)
    sk.fit(st, iters=30, lam_s=(3.0, 0.8), lam_x=(30.0, 8.0), scale=(0.12, 0.05), **kw)
    sk.refine(24)
    sk.fit(st, iters=20, lam_s=(0.8, 0.4), lam_x=(8.0, 5.0), scale=(0.05, 0.03), **kw)
    sk.refine(n_ctrl)
    sk.fit(st, iters=20, lam_s=(0.6, final[0]), lam_x=(8.0, final[1]), scale=(0.03, 0.025), **kw)
    return sk


# ---------------------------------------------------------------- メッシュ

def skin_mesh(sk, ring_step=0.01, half_samples=140):
    """当てはめた外板を三角形メッシュにする。

    戻り値: v (n,3), f (m,3), uv (n,2), grid (rings, ring_len) 頂点番号の格子。
    UV は u = 前後位置（左端が尾部）、v = 断面の周長（0 = 下面中央 → 右側面 → 0.5 = 上面中央 → 左側面 → 1）。
    尾部は縦の刃（左右幅 0）、車首は横の刃（高さ方向 0）に絞って閉じる。
    """
    from scipy.interpolate import CubicSpline
    xs = sk.xs
    n_ring = int(round((xs[-1] - xs[0]) / ring_step)) + 1
    xr = np.linspace(xs[0], xs[-1], n_ring)
    P = CubicSpline(xs, sk.P, axis=0)(xr)  # 制御点を前後方向に補間
    t = np.linspace(0, 1, half_samples)
    B = bspline_basis(sk.K, t)
    halves = np.einsum("tk,nkc->ntc", B, P)  # (rings, t, (y,z))
    halves[:, 0, 0] = 0.0
    halves[:, -1, 0] = 0.0
    # 1 周: 下面中央 → 右側（y<0）→ 上面中央 → 左側（y>0）→ 下面中央（継ぎ目で重複）
    right = halves * np.array([-1.0, 1.0])
    ring = np.concatenate([right, halves[:, -2::-1]], axis=1)  # (rings, 2*half-1, 2)
    # 端を閉じる輪
    tail = ring[0].copy()
    tail[:, 0] = 0.0
    nose = ring[-1].copy()
    zc = 0.5 * (nose[:, 1].min() + nose[:, 1].max())
    nose[:, 1] = zc + 0.15 * (nose[:, 1] - zc)
    nose[:, 0] *= 0.92
    rings = np.concatenate([tail[None], ring, nose[None]], 0)
    xr = np.concatenate([[xs[0] - 0.006], xr, [xs[-1] + 0.008]])
    R, L = rings.shape[:2]
    v = np.zeros((R, L, 3))
    v[..., 0] = xr[:, None]
    v[..., 1] = rings[..., 0]
    v[..., 2] = rings[..., 1]
    # v 座標: 各輪の周長で正規化（尾端・車首の閉じた輪は隣の輪の値を使う）
    seg = np.linalg.norm(np.diff(v, axis=1), axis=2)
    cum = np.concatenate([np.zeros((R, 1)), np.cumsum(seg, 1)], 1)
    vv = cum / np.maximum(cum[:, -1:], 1e-9)
    vv[0], vv[-1] = vv[1], vv[-2]
    uu = np.repeat(((xr - xr[0]) / (xr[-1] - xr[0]))[:, None], L, 1)
    grid = np.arange(R * L).reshape(R, L)
    a, b, c, d = grid[:-1, :-1], grid[:-1, 1:], grid[1:, 1:], grid[1:, :-1]
    # 向き: x が増える方向・周方向の外積が外向きになるように
    f = np.concatenate([np.stack([a, d, c], -1).reshape(-1, 3), np.stack([a, c, b], -1).reshape(-1, 3)])
    V = v.reshape(-1, 3)
    vol = np.einsum("ij,ij->i", V[f[:, 0]], np.cross(V[f[:, 1]], V[f[:, 2]])).sum()
    if vol < 0:
        f = f[:, ::-1].copy()
    return V, f, np.stack([uu.ravel(), vv.ravel()], -1), grid
