// The panel's navigation: drawer on small screens, page filter, remembered open sections and submenus.
(function () {
    "use strict";

    const nav = document.getElementById("opx-nav");
    if (nav) {
        const menu = document.getElementById("opx-menu");
        const close = document.getElementById("opx-nav-close");
        const scrim = document.getElementById("opx-scrim");
        const filter = document.getElementById("opx-nav-filter");
        const none = document.getElementById("opx-nav-none");
        const sections = Array.from(nav.querySelectorAll(".opx-nav-sec"));
        const parts = Array.from(nav.querySelectorAll(".opx-nav-part"));
        // sections and the submenus inside them fold the same way
        const folds = Array.from(nav.querySelectorAll("details[data-key]"));
        const drawer = window.matchMedia("(max-width: 1099px)");
        const STORE = "opdex.nav.open";

        // --- which sections are open, remembered across pages
        let remembered = null;
        try {
            remembered = JSON.parse(localStorage.getItem(STORE) || "null");
        } catch (e) {
            remembered = null;
        }
        const restore = () => {
            folds.forEach((fold) => {
                const wanted = Array.isArray(remembered) && remembered.includes(fold.dataset.key);
                fold.open = wanted || fold.hasAttribute("data-current");
            });
        };
        restore();
        let filtering = false;
        folds.forEach((fold) => {
            fold.addEventListener("toggle", () => {
                if (filtering) return;
                remembered = folds.filter((f) => f.open).map((f) => f.dataset.key);
                try {
                    localStorage.setItem(STORE, JSON.stringify(remembered));
                } catch (e) {
                    /* private mode: the menu still works, it just forgets */
                }
            });
        });
        const current = nav.querySelector(".opx-nav-group a[aria-current]");
        if (current) current.scrollIntoView({ block: "center" });

        // --- drawer
        const setOpen = (open) => {
            document.body.classList.toggle("opx-nav-open", open);
            if (menu) menu.setAttribute("aria-expanded", String(open));
            if (scrim) scrim.hidden = !open;
            if (open) filter.focus({ preventScroll: true });
            else if (menu && drawer.matches) menu.focus();
        };
        if (menu) menu.addEventListener("click", () => setOpen(!document.body.classList.contains("opx-nav-open")));
        if (close) close.addEventListener("click", () => setOpen(false));
        if (scrim) scrim.addEventListener("click", () => setOpen(false));
        drawer.addEventListener("change", () => setOpen(false));

        // --- filter
        const apply = () => {
            const words = filter.value.trim().toLowerCase().split(/\s+/).filter(Boolean);
            filtering = true;
            if (!words.length) {
                nav.querySelectorAll("[hidden]").forEach((el) => {
                    if (el !== none) el.hidden = false;
                });
                none.hidden = true;
                restore();
            } else {
                let any = false;
                sections.forEach((sec) => {
                    const title = sec.querySelector(".opx-nav-title").textContent.toLowerCase();
                    let secHit = false;
                    sec.querySelectorAll(".opx-nav-group").forEach((group) => {
                        const scope = title + " " + (group.dataset.heading || "").toLowerCase();
                        let groupHit = false;
                        group.querySelectorAll("li").forEach((li) => {
                            const text = scope + " " + li.firstElementChild.textContent.toLowerCase();
                            const hit = words.every((w) => text.includes(w));
                            li.hidden = !hit;
                            groupHit = groupHit || hit;
                        });
                        group.hidden = !groupHit;
                        if (group.tagName === "DETAILS") group.open = groupHit;
                        secHit = secHit || groupHit;
                    });
                    sec.hidden = !secHit;
                    sec.open = secHit;
                    any = any || secHit;
                });
                parts.forEach((part) => {
                    part.hidden = !part.querySelector(".opx-nav-sec:not([hidden])");
                });
                none.hidden = any;
            }
            // toggle events fire asynchronously; stop ignoring them once they have
            setTimeout(() => {
                filtering = false;
            }, 0);
        };
        filter.addEventListener("input", apply);
        filter.addEventListener("keydown", (event) => {
            if (event.key === "Enter") {
                const first = nav.querySelector(".opx-nav-sec:not([hidden]) li:not([hidden]) > a");
                if (first && filter.value.trim()) window.location.href = first.href;
            } else if (event.key === "Escape") {
                if (filter.value) {
                    filter.value = "";
                    apply();
                } else {
                    filter.blur();
                    setOpen(false);
                }
            }
        });

        document.addEventListener("keydown", (event) => {
            if (event.key === "Escape" && document.body.classList.contains("opx-nav-open")) {
                setOpen(false);
                return;
            }
            const el = event.target;
            const typing = el.isContentEditable || /^(INPUT|TEXTAREA|SELECT)$/.test(el.tagName);
            if (event.key === "/" && !typing && !event.ctrlKey && !event.metaKey && !event.altKey) {
                event.preventDefault();
                if (drawer.matches) setOpen(true);
                else filter.focus();
                filter.select();
            }
        });
    }

    // On phones the list filters start folded away, behind their own heading.
    const filters = document.getElementById("changelist-filter");
    if (filters) {
        const heading = filters.querySelector("h2, #changelist-filter-header");
        if (heading) {
            heading.addEventListener("click", () => {
                if (window.matchMedia("(max-width: 767px)").matches) filters.classList.toggle("opx-open");
            });
        }
    }
})();
