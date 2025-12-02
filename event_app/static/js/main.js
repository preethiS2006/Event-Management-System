document.addEventListener('DOMContentLoaded', () => {
  const countdowns = document.querySelectorAll('.countdown');
  countdowns.forEach(el => {
    const target = new Date(el.dataset.eventTime).getTime();
    const timer = setInterval(() => {
      const now = Date.now();
      const diff = target - now;
      if (diff <= 0) {
        el.textContent = "Event started or finished";
        clearInterval(timer);
        return;
      }
      const days = Math.floor(diff / (1000*60*60*24));
      const hours = Math.floor((diff / (1000*60*60)) % 24);
      const mins = Math.floor((diff / (1000*60)) % 60);
      const secs = Math.floor((diff / 1000) % 60);
      el.textContent = `Starts in ${days}d : ${hours}h : ${mins}m : ${secs}s`;
    }, 1000);
  });
});
