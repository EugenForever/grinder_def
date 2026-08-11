
chrome.webRequest.onAuthRequired.addListener(
    function(details) {
        return {
            authCredentials: {
                username: "xqdccnme",
                password: "s5u7iwo0kcxy"
            }
        };
    },
    {urls: ["<all_urls>"]},
    ['blocking']
);
