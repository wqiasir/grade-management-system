(function () {
    document.querySelectorAll('[data-password-toggle]').forEach(function (button) {
        var input = document.getElementById(button.getAttribute('aria-controls'));
        if (!input || input.type !== 'password') { return; }

        var label = button.getAttribute('aria-label').slice(2);
        button.hidden = false;
        button.addEventListener('click', function () {
            var show = input.type === 'password';
            input.type = show ? 'text' : 'password';
            button.textContent = show ? '隐藏' : '显示';
            button.setAttribute('aria-label', (show ? '隐藏' : '显示') + label);
            button.setAttribute('aria-pressed', String(show));
        });
    });
})();
