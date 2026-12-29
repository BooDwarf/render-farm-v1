import { useEffect } from "react";
import { useLocation } from "react-router-dom";
import { useAppConfig } from "../context/AppConfigContext";

/** Opens each page at the top, or at the section named in the address (such as /#comecar). */
export function ScrollManager() {
  const { pathname, hash, key } = useLocation();
  const { ready } = useAppConfig();

  useEffect(() => {
    const id = hash.slice(1);
    // Order links carry a secret after "#", which is never the id of an element.
    const target = /^[a-z-]+$/.test(id) ? document.getElementById(id) : null;
    if (target) target.scrollIntoView();
    else window.scrollTo(0, 0);
    // `ready` changes the height of the page, so the section has to be found again.
  }, [pathname, hash, key, ready]);

  return null;
}
