/* Escape catalog/user text before it goes into innerHTML templates.
   Product fields come from the API/admin, so a name or badge with
   markup must render as text, never as HTML (stored-XSS guard). */
function escapeHtml(value) {
    return String(value == null ? "" : value)
        .replace(/&/g, "&amp;")
        .replace(/</g, "&lt;")
        .replace(/>/g, "&gt;")
        .replace(/"/g, "&quot;")
        .replace(/'/g, "&#39;");
}

document.addEventListener("DOMContentLoaded", () => {

    setupMobileMenu();
    setupSearch();
    setupNewsletter();

    updateCartCount();
    updateWishlistCount();

    // The catalog loads live from the database (/api/products) with a
    // static fallback — wait for it before rendering product sections.
    (window.productsReady || Promise.resolve()).then(() => {
        setupHeroBestseller();
        setupPromoBanner();
        setupCategoryCounts();

        loadFeaturedProducts();
        loadProductDetails();
    });

});


/* =========================================
   FEATURED PRODUCTS
========================================= */

function loadFeaturedProducts() {

    const container = document.getElementById("featuredProducts");

    if (!container || typeof products === "undefined") {
        return;
    }

    const featuredProducts = products.slice(0, 4);

    container.innerHTML = featuredProducts
        .map(product => createHomepageProductCard(product))
        .join("");
}


/* =========================================
   PRODUCT CARD
========================================= */

function createHomepageProductCard(product) {

    const wishlist = getWishlist();
    const isWishlisted = wishlist.includes(Number(product.id));

    return `
        <div class="product-card"
             data-product-id="${Number(product.id)}"
             onclick="openProduct(${Number(product.id)})">

            <div class="product-image">

                ${
                    product.badge
                        ? `<span class="product-badge">${escapeHtml(product.badge)}</span>`
                        : ""
                }

                <button
                    class="product-wishlist ${isWishlisted ? "active" : ""}"
                    data-wishlist-id="${Number(product.id)}"
                    onclick="event.stopPropagation(); addToWishlist(${Number(product.id)})"
                >
                    <i class="${isWishlisted ? "fa-solid" : "fa-regular"} fa-heart"></i>
                </button>

                <button
                    class="add-to-cart-btn"
                    data-product-id="${Number(product.id)}"
                    onclick="event.stopPropagation(); addProductToCartFromCard(${Number(product.id)})"
                >
                    <i class="fa-solid fa-cart-shopping"></i>
                    Add to Cart
                </button>

                <img
                    src="${escapeHtml(getProductImage(product))}"
                    alt="${escapeHtml(product.name)}"
                    loading="lazy"
                    onerror="this.style.display='none'"
                >

                <div class="product-image-placeholder">
                    <i class="fa-solid ${escapeHtml(product.icon)}"></i>
                </div>

            </div>

            <div class="product-info">

                <span class="product-category">
                    ${escapeHtml(product.category)}
                </span>

                <h3 class="product-name">
                    ${escapeHtml(product.name)}
                </h3>

                <div class="product-rating">
                    <span>
                        ${createStars(product.rating)}
                    </span>

                    <small>
                        (${Number(product.reviews) || 0})
                    </small>
                </div>

                <div class="product-price">

                    <span class="current-price">
                        ₹${Number(product.price).toLocaleString("en-IN")}
                    </span>

                    ${
                        product.oldPrice
                            ? `<span class="old-price">
                                ₹${Number(product.oldPrice).toLocaleString("en-IN")}
                               </span>`
                            : ""
                    }

                </div>

            </div>

        </div>
    `;
}


/* =========================================
   STARS
========================================= */

function createStars(rating) {

    let stars = "";

    for (let i = 1; i <= 5; i++) {

        if (rating >= i) {
            stars += "★";
        } else {
            stars += "☆";
        }

    }

    return stars;
}


/* =========================================
   OPEN PRODUCT
========================================= */

function openProduct(productId) {

    window.location.href =
        `product-details.html?id=${productId}`;
}


/* =========================================
   PRODUCT DETAILS
========================================= */

let currentProduct = null;
let selectedSize = "M";
let selectedColor = "Black";
let productQuantity = 1;


function loadProductDetails() {

    const productName = document.getElementById("productName");

    if (!productName || typeof products === "undefined") {
        return;
    }

    const params = new URLSearchParams(window.location.search);
    const productId = Number(params.get("id"));

    currentProduct = products.find(
        product => Number(product.id) === productId
    );

    if (!currentProduct) {

        const productContent =
            document.getElementById("productContent");

        const productNotFound =
            document.getElementById("productNotFound");

        if (productContent) {
            productContent.style.display = "none";
        }

        if (productNotFound) {
            productNotFound.style.display = "block";
        }

        return;
    }

    renderProductDetails(currentProduct);
    // Record the visit for the "Recently viewed" strip (localStorage,
    // js/recently-viewed.js) — guarded so the page works when that
    // script is not loaded.
    if (typeof RecentlyViewed !== "undefined" && RecentlyViewed.record) {
        RecentlyViewed.record(currentProduct);
    }
    loadRelatedProducts(currentProduct);
    loadProductReviews(productId);
}


/* =========================================
   RENDER PRODUCT DETAILS
========================================= */

function renderProductDetails(product) {

    const category =
        document.getElementById("productCategory");

    const name =
        document.getElementById("productName");

    const ratingStars =
        document.getElementById("productRatingStars");

    const ratingText =
        document.getElementById("productRatingText");

    const price =
        document.getElementById("productPrice");

    const oldPrice =
        document.getElementById("productOldPrice");

    const discount =
        document.getElementById("productDiscount");

    const description =
        document.getElementById("productDescription");

    const badge =
        document.getElementById("productBadge");

    const breadcrumb =
        document.getElementById("breadcrumbProduct");


    if (category) {
        category.textContent = product.category;
    }

    if (name) {
        name.textContent = product.name;
    }

    if (ratingStars) {
        ratingStars.textContent =
            createStars(product.rating);
    }

    if (ratingText) {
        ratingText.textContent =
            `${Number(product.rating) || 0} (${Number(product.reviews) || 0} reviews)`;
    }

    if (price) {
        price.textContent =
            `₹${Number(product.price).toLocaleString("en-IN")}`;
    }

    if (oldPrice) {

        if (product.oldPrice) {

            oldPrice.textContent =
                `₹${Number(product.oldPrice).toLocaleString("en-IN")}`;

            oldPrice.style.display = "inline";

        } else {

            oldPrice.style.display = "none";

        }
    }


    if (discount) {

        if (product.oldPrice) {

            const discountValue =
                Math.round(
                    ((product.oldPrice - product.price) /
                    product.oldPrice) * 100
                );

            discount.textContent =
                `${discountValue}% OFF`;

            discount.style.display = "inline";

        } else {

            discount.style.display = "none";

        }
    }


    const stock = document.getElementById("productStock");

    if (stock) {

        const stockCount =
            product && product.stock != null
                ? Number(product.stock)
                : null;

        if (stockCount == null || isNaN(stockCount) || stockCount > 5) {

            stock.style.display = "none";

        } else if (stockCount <= 0) {

            stock.textContent = "Out of stock";
            stock.className = "product-stock-line out";
            stock.style.display = "block";

        } else {

            stock.textContent =
                "Only " + stockCount + " left in stock — order soon";
            stock.className = "product-stock-line low";
            stock.style.display = "block";

        }

    }


    if (description) {
        description.textContent = product.description;
    }


    if (badge) {

        if (product.badge) {

            badge.textContent = product.badge;
            badge.style.display = "block";

        } else {

            badge.style.display = "none";

        }
    }


    if (breadcrumb) {
        breadcrumb.textContent = product.name;
    }


    setupProductImages(product);

    updateProductWishlistButton();

    setupStockNotify(product);

}
/* =========================================
   NOTIFY ME WHEN BACK IN STOCK
========================================= */

// localStorage remembers which products this browser already asked to be
// notified about, so the "already registered" state survives a reload
// even though the alert list itself is never exposed by the API.
const STOCK_NOTIFY_KEY = "shopease_stock_alerts";

function getStockNotifyIds() {

    try {

        const ids =
            JSON.parse(
                localStorage.getItem(STOCK_NOTIFY_KEY)
            ) || [];

        return [...new Set(ids.map(Number).filter(id => !Number.isNaN(id)))];

    } catch (e) {

        return [];

    }

}

function markStockNotified(productId) {

    const ids = getStockNotifyIds();

    if (!ids.includes(Number(productId))) {
        ids.push(Number(productId));
    }

    try {
        localStorage.setItem(STOCK_NOTIFY_KEY, JSON.stringify(ids));
    } catch (e) {
        /* storage unavailable - the server still reports
           already_registered on the next attempt */
    }

}

function setupStockNotify(product) {

    const box =
        document.getElementById("stockNotifyBox");

    const form =
        document.getElementById("stockNotifyForm");

    const message =
        document.getElementById("stockNotifyMessage");

    if (!box || !form || !message) {
        return;
    }

    const addCartButton =
        document.querySelector(".purchase-row .add-cart-button");

    const buyNowButton =
        document.querySelector(".buy-now-button");

    const stock =
        product && product.stock != null
            ? Number(product.stock)
            : null;

    const outOfStock =
        stock != null && !isNaN(stock) && stock <= 0;

    // In stock (or stock unknown, e.g. offline fallback data): no
    // notify box, and the purchase buttons stay as they were.
    if (!outOfStock) {

        box.style.display = "none";

        if (addCartButton) {
            addCartButton.style.display = "";
        }

        if (buyNowButton) {
            buyNowButton.style.display = "";
        }

        return;
    }

    // Out of stock: hide the buttons that would sell a product with
    // no stock, and show the notify-me form instead.
    if (addCartButton) {
        addCartButton.style.display = "none";
    }

    if (buyNowButton) {
        buyNowButton.style.display = "none";
    }

    box.style.display = "block";

    const emailInput =
        document.getElementById("stockNotifyEmail");

    const button =
        document.getElementById("stockNotifyButton");

    // Already registered from this browser: show that state, no form.
    if (getStockNotifyIds().includes(Number(product.id))) {

        form.style.display = "none";

        message.textContent =
            "You're on the list \u2014 we'll email you as soon as it's back in stock.";

        message.style.display = "block";

        return;
    }

    form.style.display = "";

    message.style.display = "none";

    form.onsubmit = async event => {

        event.preventDefault();

        const email = (emailInput.value || "").trim();

        if (!email) {
            return;
        }

        button.disabled = true;
        button.textContent = "Saving\u2026";

        try {

            if (
                typeof ShopEaseAPI === "undefined" ||
                typeof ShopEaseAPI.notifyWhenBackInStock !== "function"
            ) {
                throw new Error("Notification service is unavailable");
            }

            const result =
                await ShopEaseAPI.notifyWhenBackInStock(product.id, email);

            markStockNotified(product.id);

            form.style.display = "none";

            message.textContent =
                result && result.already_registered
                    ? "You're already on the list \u2014 we'll email you as soon as it's back in stock."
                    : "You're on the list \u2014 we'll email you as soon as it's back in stock.";

            message.style.display = "block";

        } catch (err) {

            showToast(
                err.message ||
                "We couldn't save your notification. Please try again."
            );

        } finally {

            button.disabled = false;
            button.textContent = "Notify me";

        }

    };

}


/* =========================================
   PRODUCT IMAGES
========================================= */

function setupProductImages(product) {

    const imagePaths = [
        getProductImage(product),
        getProductImage(product),
        getProductImage(product),
        getProductImage(product)
    ];


    const mainImage =
        document.getElementById("mainProductImage");

    const placeholder =
        document.getElementById("mainImagePlaceholder");


    if (mainImage) {

        mainImage.src = imagePaths[0];

        mainImage.onload = () => {

            mainImage.style.display = "block";

            if (placeholder) {
                placeholder.style.display = "none";
            }

        };

        mainImage.onerror = () => {

            mainImage.style.display = "none";

            if (placeholder) {
                placeholder.style.display = "flex";
            }

        };

    }


    imagePaths.forEach((path, index) => {

        const thumbnail =
            document.getElementById(`thumbnail${index + 1}`);

        if (!thumbnail) {
            return;
        }

        thumbnail.src = path;

        thumbnail.onload = () => {

            thumbnail.style.display = "block";

            const placeholder =
                thumbnail.parentElement.querySelector(
                    ".thumbnail-placeholder"
                );

            if (placeholder) {
                placeholder.style.display = "none";
            }

        };

        thumbnail.onerror = () => {

            thumbnail.style.display = "none";

            const placeholder =
                thumbnail.parentElement.querySelector(
                    ".thumbnail-placeholder"
                );

            if (placeholder) {
                placeholder.style.display = "flex";
            }

        };

    });

}


/* =========================================
   CHANGE PRODUCT IMAGE
========================================= */

function changeProductImage(index, thumbnailButton) {

    if (!currentProduct) {
        return;
    }

    const path = getProductImage(currentProduct);

    const mainImage =
        document.getElementById("mainProductImage");

    const placeholder =
        document.getElementById("mainImagePlaceholder");


    document
        .querySelectorAll(".product-thumbnail")
        .forEach(button => {
            button.classList.remove("active");
        });

    if (thumbnailButton) {
        thumbnailButton.classList.add("active");
    }


    if (mainImage) {

        mainImage.src = path;

        mainImage.onload = () => {

            mainImage.style.display = "block";

            if (placeholder) {
                placeholder.style.display = "none";
            }

        };

        mainImage.onerror = () => {

            mainImage.style.display = "none";

            if (placeholder) {
                placeholder.style.display = "flex";
            }

        };

    }

}


/* =========================================
   SIZE SELECTION
========================================= */

function selectSize(button) {

    document
        .querySelectorAll(".size-button")
        .forEach(item => {
            item.classList.remove("active");
        });

    button.classList.add("active");

    selectedSize = button.textContent.trim();

}


/* =========================================
   COLOR SELECTION
========================================= */

function selectColor(button) {

    document
        .querySelectorAll(".color-button")
        .forEach(item => {
            item.classList.remove("active");
        });

    button.classList.add("active");

    selectedColor =
        button.dataset.color || "Black";

}


/* =========================================
   QUANTITY
========================================= */

function changeQuantity(amount) {

    productQuantity += amount;

    if (productQuantity < 1) {
        productQuantity = 1;
    }

    if (productQuantity > 10) {
        productQuantity = 10;
    }

    const quantityElement =
        document.getElementById("productQuantity");

    if (quantityElement) {
        quantityElement.textContent =
            productQuantity;
    }

}


/* =========================================
   ADD CURRENT PRODUCT TO CART
========================================= */

function addCurrentProductToCart(buyNow = false) {

    if (!currentProduct) {
        return;
    }


    let cart =
        JSON.parse(localStorage.getItem("cart")) || [];


    const existingItem = cart.find(item =>
        Number(item.id) === Number(currentProduct.id) &&
        item.size === selectedSize &&
        item.color === selectedColor
    );


    if (existingItem) {

        existingItem.quantity += productQuantity;

    } else {

        cart.push({
            id: Number(currentProduct.id),
            quantity: productQuantity,
            size: selectedSize,
            color: selectedColor
        });

    }


    localStorage.setItem(
        "cart",
        JSON.stringify(cart)
    );


    updateCartCount();


    if (buyNow) {

        window.location.href = "cart.html";

    } else {

        showToast(
            `${currentProduct.name} added to cart`
        );

    }

}


/* =========================================
   WISHLIST
========================================= */

function getWishlist() {

    return JSON.parse(
        localStorage.getItem("wishlist")
    ) || [];

}


function addProductToCartFromCard(productId) {
    const product = products.find(item => Number(item.id) === Number(productId));

    if (!product) {
        return;
    }

    let cart = JSON.parse(localStorage.getItem("cart")) || [];
    const existingItem = cart.find(item => Number(item.id) === Number(product.id));

    if (existingItem) {
        existingItem.quantity = (Number(existingItem.quantity) || 1) + 1;
    } else {
        cart.push({
            id: Number(product.id),
            quantity: 1,
            size: "M",
            color: "Black"
        });
    }

    localStorage.setItem("cart", JSON.stringify(cart));
    updateCartCount();
    showToast(`${product.name} added to cart`);
}

function addToWishlist(productId) {

    let wishlist = getWishlist();

    productId = Number(productId);


    if (wishlist.includes(productId)) {

        wishlist = wishlist.filter(
            id => Number(id) !== productId
        );

        showToast("Removed from wishlist");

    } else {

        wishlist.push(productId);

        showToast("Added to wishlist");

    }

    wishlist = [...new Set(wishlist.map(Number).filter(id => !Number.isNaN(id)))];

    localStorage.setItem(
        "wishlist",
        JSON.stringify(wishlist)
    );


    updateWishlistCount();


    const currentButton =
        document.getElementById(
            "productWishlistButton"
        );

    if (currentButton && currentProduct) {
        updateProductWishlistButton();
    }

    const productButtons = document.querySelectorAll(".product-wishlist");
    productButtons.forEach(button => {
        const buttonId = Number(button.dataset.wishlistId);
        if (buttonId === productId) {
            if (wishlist.includes(productId)) {
                button.classList.add("active");
                button.innerHTML = '<i class="fa-solid fa-heart"></i>';
            } else {
                button.classList.remove("active");
                button.innerHTML = '<i class="fa-regular fa-heart"></i>';
            }
        }
    });

}


/* =========================================
   PRODUCT PAGE WISHLIST
========================================= */

function toggleProductWishlist() {

    if (!currentProduct) {
        return;
    }

    addToWishlist(currentProduct.id);

}


function updateProductWishlistButton() {

    const button =
        document.getElementById(
            "productWishlistButton"
        );

    if (!button || !currentProduct) {
        return;
    }


    const wishlist = getWishlist();

    const isWishlisted =
        wishlist.includes(
            Number(currentProduct.id)
        );


    if (isWishlisted) {

        button.classList.add("active");

        button.innerHTML =
            `<i class="fa-solid fa-heart"></i>`;

    } else {

        button.classList.remove("active");

        button.innerHTML =
            `<i class="fa-regular fa-heart"></i>`;

    }

}


/* =========================================
   WISHLIST COUNT
========================================= */

function updateWishlistCount() {

    const countElement =
        document.getElementById("wishlistCount");

    if (!countElement) {
        return;
    }

    const wishlist = getWishlist();

    countElement.textContent =
        wishlist.length;

}


/* =========================================
   CART COUNT
========================================= */

function updateCartCount() {

    const countElement =
        document.getElementById("cartCount");

    if (!countElement) {
        return;
    }


    const cart =
        JSON.parse(localStorage.getItem("cart")) || [];


    const totalQuantity =
        cart.reduce(
            (total, item) =>
                total + Number(item.quantity || 0),
            0
        );


    countElement.textContent =
        totalQuantity;

}


/* =========================================
   RELATED PRODUCTS
========================================= */

async function loadRelatedProducts(product) {

    const container =
        document.getElementById(
            "relatedProductsGrid"
        );

    if (!container || typeof products === "undefined") {
        return;
    }


    // Prefer the backend: same category, in-stock first, rated first.
    // Falls back to the local catalog when the API is unavailable.
    if (
        typeof ShopEaseAPI !== "undefined" &&
        typeof ShopEaseAPI.relatedProducts === "function"
    ) {

        try {

            const items =
                await ShopEaseAPI.relatedProducts(product.id, 4);

            if (Array.isArray(items) && items.length) {

                const mapped = items.map(function (item) {

                    return (typeof mapApiProduct === "function")
                        ? mapApiProduct(item)
                        : item;

                });

                container.innerHTML =
                    mapped
                        .map(function (item) {
                            return createHomepageProductCard(item);
                        })
                        .join("");

                return;

            }

        } catch (err) {

            // Backend down or slow: use the local catalog below.

        }

    }


    let relatedProducts =
        products.filter(item =>
            item.id !== product.id &&
            String(item.category || item.categorySlug || "") ===
            String(product.category || product.categorySlug || "")
        );


    if (relatedProducts.length < 4) {

        const additionalProducts =
            products.filter(item =>
                item.id !== product.id &&
                !relatedProducts.includes(item)
            );

        relatedProducts =
            relatedProducts.concat(
                additionalProducts
            );

    }


    relatedProducts =
        relatedProducts.slice(0, 4);


    container.innerHTML =
        relatedProducts
            .map(product => createHomepageProductCard(product))
            .join("");

}


/* =========================================
   MOBILE MENU
========================================= */

function setupMobileMenu() {

    const menuButton =
        document.getElementById("mobileMenuBtn") ||
        document.getElementById("mobileMenuButton");

    const navMenu =
        document.getElementById("navMenu") ||
        document.querySelector(".mobile-menu");


    if (!menuButton || !navMenu) {
        return;
    }

    menuButton.addEventListener("click", () => {

        if (navMenu.classList.contains("active") || navMenu.classList.contains("show")) {
            navMenu.classList.remove("active", "show");
        } else {
            navMenu.classList.add("active", "show");
        }

        const icon =
            menuButton.querySelector("i");

        if (icon) {
            if (navMenu.classList.contains("active") || navMenu.classList.contains("show")) {
                icon.classList.remove("fa-bars");
                icon.classList.add("fa-xmark");
            } else {
                icon.classList.remove("fa-xmark");
                icon.classList.add("fa-bars");
            }
        }

    });

}


/* =========================================
   SEARCH
========================================= */

function setupSearch() {

    const openSearch =
        document.getElementById("openSearch") ||
        document.getElementById("searchButton");

    const closeSearch =
        document.getElementById("closeSearch") ||
        document.getElementById("searchClose");

    const overlay =
        document.getElementById("searchOverlay");

    const input =
        document.getElementById("searchInput");

    const submit =
        document.getElementById("searchSubmit");


    if (!overlay || !openSearch) {
        return;
    }

    const openOverlay = () => {
        overlay.classList.add("active");
        if (input) {
            setTimeout(() => input.focus(), 100);
        }
    };

    const closeOverlay = () => {
        overlay.classList.remove("active");
    };

    openSearch.addEventListener("click", openOverlay);

    if (closeSearch) {
        closeSearch.addEventListener("click", closeOverlay);
    }

    if (submit) {
        submit.addEventListener("click", () => {
            if (input && input.value.trim()) {
                closeOverlay();
            }
        });
    }

    overlay.addEventListener("click", event => {
        if (event.target === overlay) {
            closeOverlay();
        }
    });

}


/* =========================================
   NEWSLETTER
========================================= */

function setupNewsletter() {

    const form =
        document.getElementById("newsletterForm");

    if (!form) {
        return;
    }


    form.addEventListener("submit", async event => {

        event.preventDefault();
        const email = document.getElementById("newsletterEmail");
        const button = form.querySelector('button[type="submit"]');
        if (!email || !email.value.trim()) return;

        const originalLabel = button ? button.textContent : "";
        if (button) {
            button.disabled = true;
            button.textContent = "Subscribing…";
        }
        try {
            if (typeof ShopEaseAPI === "undefined") {
                throw new Error("Newsletter service is unavailable");
            }
            await ShopEaseAPI.subscribeNewsletter(email.value.trim());
            form.reset();
            showToast("You're on the list — watch your inbox for offers.");
        } catch (error) {
            showToast(error.message || "We couldn't save your subscription. Please try again.");
        } finally {
            if (button) {
                button.disabled = false;
                button.textContent = originalLabel;
            }
        }

    });

}


/* =========================================
   TOAST
========================================= */

let toastHideTimer = null;

function showToast(message) {

    const toast =
        document.getElementById("toast");

    const toastMessage =
        document.getElementById("toastMessage") || toast;


    if (!toast) {
        return;
    }

    // Screen readers only announce the toast when it is a live
    // region; most pages ship it as a plain div, so set it here
    // (cart.html already has it; leave that markup untouched).
    if (!toast.getAttribute("aria-live")) {
        toast.setAttribute("role", "status");
        toast.setAttribute("aria-live", "polite");
    }

    toastMessage.textContent = message;

    toast.classList.add("show");

    // A second toast restarts the clock instead of being hidden
    // early by the first toast's timer.
    if (toastHideTimer !== null) {
        clearTimeout(toastHideTimer);
    }

    toastHideTimer = setTimeout(() => {

        toast.classList.remove("show");
        toastHideTimer = null;

    }, 2500);

}


/* =========================================
   HERO BESTSELLER CARD (real top-rated product)
========================================= */

function setupHeroBestseller() {

    const card = document.getElementById("heroBestseller");

    if (!card || typeof products === "undefined" || !Array.isArray(products)) {
        return;
    }

    const top = [...products]
        .filter(p => p && p.rating)
        .sort((a, b) => (b.rating - a.rating) || ((b.reviews || 0) - (a.reviews || 0)))[0];

    if (!top) {
        return;
    }

    const img = (typeof getProductImage === "function")
        ? getProductImage(top)
        : (top.image || "assets/images/products/placeholder.jpg");

    const price = (typeof formatPrice === "function")
        ? formatPrice(top.price)
        : ("\u20b9" + top.price);

    card.innerHTML = `
        <img src="${escapeHtml(img)}" alt="${escapeHtml(top.name)}"
             onerror="this.src='assets/images/products/placeholder.jpg'">
        <span class="hero-card-text">
            <span class="hero-card-label">Bestseller</span>
            <strong>${escapeHtml(top.name)}</strong>
            <span class="hero-card-meta">${price} &middot; <i class="fa-solid fa-star"></i> ${Number(top.rating) || 0} (${Number(top.reviews) || 0})</span>
        </span>`;

    card.addEventListener("click", () => {
        window.location.href = `product-details.html?id=${Number(top.id)}`;
    });
}


/* =========================================
   PROMO BANNER (real max discount)
========================================= */

function setupPromoBanner() {

    if (typeof products === "undefined" || !Array.isArray(products)) {
        return;
    }

    let best = null;
    let bestDiscount = 0;

    products.forEach(p => {
        const d = (typeof getDiscountPercentage === "function")
            ? getDiscountPercentage(p) : 0;
        if (d > bestDiscount) {
            bestDiscount = d;
            best = p;
        }
    });

    if (!best || bestDiscount <= 0) {
        return;
    }

    const title = document.getElementById("promoTitle");
    const sub = document.getElementById("promoSub");
    const img = document.getElementById("promoImage");

    if (title) {
        title.innerHTML = `Up to ${bestDiscount}% off<br>top-rated picks`;
    }

    if (sub) {
        sub.textContent =
            `Including the ${best.name} \u2014 rated ${best.rating}/5 by ${best.reviews || 0} customers.`;
    }

    if (img) {
        img.src = (typeof getProductImage === "function")
            ? getProductImage(best)
            : best.image;
        img.alt = best.name;
        img.onerror = function () {
            this.src = "assets/images/products/placeholder.jpg";
        };
        img.style.cursor = "pointer";
        img.addEventListener("click", () => {
            window.location.href = `product-details.html?id=${best.id}`;
        });
    }
}


/* =========================================
   CATEGORY PRODUCT COUNTS (real numbers)
========================================= */

function setupCategoryCounts() {

    if (typeof products === "undefined" || !Array.isArray(products)) {
        return;
    }

    document.querySelectorAll("[data-count-for]").forEach(el => {
        const cat = el.getAttribute("data-count-for");
        el.textContent = products.filter(p => p.category === cat).length;
    });
}

/* ===== REVIEWS BLOCK START ===== */

/* =========================================
   PRODUCT REVIEWS (product-details.html)
   The reviews API existed (GET/POST/PUT /api/products/:id/reviews) but
   no page ever called it — the product page showed only the average
   rating. This wires it up: the list renders from the API, and a
   signed-in shopper can write a review (a second submit updates the
   existing review instead of failing on the API's 409).
========================================= */

/* Escape user-typed review text before it goes into innerHTML. */
function escReviewHtml(value) {
    return String(value || "")
        .replace(/&/g, "&amp;")
        .replace(/</g, "&lt;")
        .replace(/>/g, "&gt;")
        .replace(/"/g, "&quot;");
}


function renderProductReviews(items, average, total) {
    const list = document.getElementById("reviewsList");
    const summary = document.getElementById("reviewsSummary");

    if (summary) {
        summary.textContent =
            total > 0
                ? total + (total === 1 ? " review" : " reviews") +
                    (average ? " \u00b7 average " + average + "/5" : "")
                : "No reviews yet \u2014 be the first to review this product.";
    }

    if (!list) {
        return;
    }

    if (!items || items.length === 0) {
        list.innerHTML = "";
        return;
    }

    list.innerHTML = items.map(function (r) {
        const when = String(r.created_at || "").slice(0, 10);
        return (
            '<article class="review-card">' +
            '<div class="review-card-head"><span class="review-stars">' +
            createStars(r.rating) +
            "</span><strong>" + escReviewHtml(r.title) + "</strong></div>" +
            "<p>" + escReviewHtml(r.comment) + "</p>" +
            '<div class="review-meta">' + escReviewHtml(r.user_name || "ShopEase customer") +
            (when ? " \u00b7 " + when : "") +
            (r._own ? " \u00b7 Your review" : "") +
            "</div></article>"
        );
    }).join("");
}


async function loadProductReviews(productId) {
    const section = document.getElementById("productReviewsSection");

    if (!section) {
        return;
    }

    const formWrap = document.getElementById("reviewFormWrap");
    const loginPrompt = document.getElementById("reviewsLoginPrompt");
    const form = document.getElementById("reviewForm");

    if (typeof ShopEaseAPI === "undefined" || !ShopEaseAPI.getReviews) {
        const summary = document.getElementById("reviewsSummary");
        if (summary) {
            summary.textContent = "Reviews are unavailable offline.";
        }
        return;
    }

    /* Whose review is whose, so the shopper's own review can be marked
       and prefilled for editing. */
    let myId = null;

    try {
        if (ShopEaseAPI.isLoggedIn) {
            const me = await ShopEaseAPI.getProfile();
            myId = me && me.user ? me.user.id : (me ? me.id : null);
        }
    } catch (e) {
        myId = null;
    }

    if (formWrap) {
        formWrap.hidden = !ShopEaseAPI.isLoggedIn;
    }

    if (loginPrompt) {
        loginPrompt.hidden = !!ShopEaseAPI.isLoggedIn;
    }

    try {
        const data = await ShopEaseAPI.getReviews(productId, { per_page: 10 });
        const items = (data.items || []).map(function (r) {
            r._own = myId !== null && Number(r.user_id) === Number(myId);
            return r;
        });

        renderProductReviews(items, data.average_rating, data.total);

        /* The header rating comes from the (possibly stale) catalog, so
           refresh it from the live review figures too. */
        const ratingText = document.getElementById("productRatingText");

        if (ratingText && data.total > 0) {
            ratingText.textContent =
                data.average_rating + " (" + data.total +
                (data.total === 1 ? " review)" : " reviews)");
        }

        /* Prefill the form with the shopper's own review, if any — the
           submit then updates it instead of posting a duplicate. */
        const own = items.find(function (r) { return r._own; });

        if (own && form) {
            const rating = document.getElementById("reviewRating");
            const title = document.getElementById("reviewTitle");
            const comment = document.getElementById("reviewComment");
            const button = document.getElementById("reviewSubmitButton");

            if (rating) rating.value = String(own.rating);
            if (title) title.value = own.title || "";
            if (comment) comment.value = own.comment || "";
            if (button) button.textContent = "Update review";
        }
    } catch (e) {
        const summary = document.getElementById("reviewsSummary");

        if (summary) {
            summary.textContent = "Could not load reviews.";
        }
    }

    if (form && !form.dataset.reviewsBound) {
        form.dataset.reviewsBound = "1";
        form.addEventListener("submit", function (event) {
            submitProductReview(event, productId);
        });
    }
}


async function submitProductReview(event, productId) {
    if (event && event.preventDefault) {
        event.preventDefault();
    }

    const message = document.getElementById("reviewFormMessage");
    const rating = document.getElementById("reviewRating");
    const title = document.getElementById("reviewTitle");
    const comment = document.getElementById("reviewComment");

    const review = {
        rating: Number(rating ? rating.value : 0),
        title: (title ? title.value : "").trim(),
        comment: (comment ? comment.value : "").trim()
    };

    if (message) {
        message.textContent = "";
    }

    try {
        try {
            await ShopEaseAPI.addReview(productId, review);
        } catch (e) {
            /* One review per shopper: a 409 means "update it instead". */
            if (/already reviewed/i.test(e.message || "")) {
                await ShopEaseAPI.updateReview(productId, review);
            } else {
                throw e;
            }
        }

        if (message) {
            message.textContent = "Thanks \u2014 your review is live.";
        }

        await loadProductReviews(productId);
    } catch (e) {
        if (message) {
            message.textContent = e.message || "Could not save your review.";
        }
    }
}

/* ===== REVIEWS BLOCK END ===== */
